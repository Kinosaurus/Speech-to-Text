"""Cache-aware Nemotron streaming with live phrase hints.

Follows installed NeMo CacheAwareStreamingAudioBuffer / conformer_stream_step.
Only received audio is preprocessed. Centered STFT frames whose right window
is not yet available are withheld until a later packet or EOF. Prefix feature
recomputation is deliberately simple; its cost IS included in measured latency.
No whole-file recognition or future-audio feature normalization is performed.
"""
import numpy as np
from books_to_life.runtime.nemo_parakeet import hint_phrases


def reset_hint_state(computer, state):
    """Nemotron retains an individual state item, not Parakeet's batched state."""
    if state is not None:
        for index, fusion in enumerate(computer._all_fusion_models_with_params()):
            if fusion.is_multi_model:
                state.fusion_state_list[index] = fusion.model.get_init_states(1, bos=False)[0]


def load_model(path, chunk_ms=160, *, enable_hints=True):
    import torch
    from nemo.collections.asr.models import ASRModel
    from nemo.collections.asr.parts.submodules.rnnt_decoding import RNNTDecodingConfig
    from omegaconf import OmegaConf
    contexts = {80: 0, 160: 1, 560: 6, 1120: 13}
    if chunk_ms not in contexts:
        raise ValueError('Nemotron chunk_ms must be 80, 160, 560 or 1120')
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA required')
    model = ASRModel.restore_from(str(path), map_location=torch.device('cuda'))
    model.freeze()
    model.eval()
    model.to(device='cuda', dtype=torch.bfloat16)
    if model.cfg.encoder.att_context_style != 'chunked_limited':
        raise ValueError('Expected cache-aware chunked Nemotron')
    if str(model.cfg.preprocessor.normalize).lower() not in ('na', 'none'):
        raise ValueError('Nemotron streaming requires features without whole-utterance normalization')
    model.preprocessor.featurizer.dither = 0.0
    model.preprocessor.featurizer.pad_to = 0
    model.encoder.set_default_att_context_size([70, contexts[chunk_ms]])
    cfg = OmegaConf.structured(RNNTDecodingConfig())
    cfg.strategy = 'greedy_batch'
    cfg.greedy.loop_labels = True
    cfg.greedy.use_cuda_graph_decoder = False
    cfg.greedy.preserve_alignments = False
    cfg.greedy.enable_per_stream_biasing = enable_hints
    cfg.fused_batch_size = -1
    model.change_decoding_strategy(cfg)
    return model


class _Decoder:
    """One RNN-T predictor and its independent, replaceable phrase graph."""

    def __init__(self, model, boost):
        self.model = model
        self.previous_hypotheses = None
        self.text = ''
        self._biasing_request = None
        self._hint_phrases = ()
        self._hint_boost = boost

    def _replace_hints(self, phrases):
        """Replace the phrase graph between calls, retaining the live hypothesis."""
        if phrases == self._hint_phrases:
            return False
        from nemo.collections.asr.parts.context_biasing.biasing_multi_model import BiasingRequestItemConfig
        from nemo.collections.asr.parts.context_biasing.boosting_graph_batched import BoostingTreeModelConfig
        from nemo.collections.asr.parts.utils.rnnt_utils import Hypothesis

        computer = self.model.decoding.decoding.decoding_computer
        if not computer.per_stream_biasing_enabled:
            raise ValueError('Load the Nemotron model with enable_hints=True before supplying phrases.')
        graph = computer.biasing_multi_model
        request = None
        if phrases:
            request = BiasingRequestItemConfig(
                boosting_model_cfg=BoostingTreeModelConfig(key_phrases_list=list(phrases),
                                                           context_score=1.0, depth_scaling=2.0),
                boosting_model_alpha=self._hint_boost,
                auto_manage_multi_model=False,
            )
            request.add_to_multi_model(self.model.tokenizer, graph)
        try:
            if self.previous_hypotheses is None:
                self.previous_hypotheses = [Hypothesis.empty_with_biasing_cfg(request)]
            else:
                hypothesis = self.previous_hypotheses[0]
                state = hypothesis.dec_state
                if state is not None:
                    # The old graph node IDs are invalid in the new graph.
                    # Keep encoder caches, RNNT predictor state and past tokens.
                    reset_hint_state(computer, state)
                hypothesis.biasing_cfg = request
        except Exception:
            if request is not None:
                request.remove_from_multi_model(graph)
            raise
        old_request = self._biasing_request
        self._biasing_request = request
        self._hint_phrases = phrases
        if old_request is not None:
            old_request.remove_from_multi_model(graph)
        return True

    def _decode(self, encoded, lengths):
        self.previous_hypotheses = self.model.decoding.rnnt_decoder_predictions_tensor(
            encoder_output=encoded, encoded_lengths=lengths, return_hypotheses=True,
            partial_hypotheses=self.previous_hypotheses)
        self.text = self.previous_hypotheses[0].text

    def close(self):
        if self._biasing_request is not None:
            computer = self.model.decoding.decoding.decoding_computer
            self._biasing_request.remove_from_multi_model(computer.biasing_multi_model)
            self._biasing_request = None


def _phrases(value):
    return tuple(hint_phrases(value) if value is None or isinstance(value, str) else value)


class NemotronSession(_Decoder):
    """The primary decoder owns the acoustic stream shared with the optional short decoder."""

    @property
    def configuration(self):
        result = dict(chunk_ms=self.chunk_ms, att_context=[70, self.chunk_ms // 80 - 1], boost=self._hint_boost)
        if self.nemotron_mode:
            result['nemotron_mode'] = self.nemotron_mode
        if self.short is not None:
            result['short_boost'] = self.short._hint_boost
        return result

    def __init__(self, model, *, chunk_ms=160, phrases=(), boost=1.0, nemotron_mode=None, short_phrases=None):
        if nemotron_mode not in (None, 'original', 'dual'):
            raise ValueError('Unknown Nemotron mode.')
        if nemotron_mode and chunk_ms != 160:
            raise ValueError('Reading Pod modes require a Nemotron server with 160 ms chunks.')
        from nemo.collections.asr.parts.utils.streaming_utils import CacheAwareStreamingAudioBuffer
        super().__init__(model, 1.3 if nemotron_mode else boost)
        self.nemotron_mode = nemotron_mode
        self.short = _Decoder(model, 1.0) if nemotron_mode == 'dual' else None
        self.chunk_ms = chunk_ms
        self.buffer = CacheAwareStreamingAudioBuffer(model, online_normalization=False)
        self.raw = np.empty(0, dtype=np.float32)
        self.cache_channel, self.cache_time, self.cache_length = model.encoder.get_initial_cache_state(batch_size=1)
        self.previous_pred = None
        self.finalized = False
        self.processed_frames = 0
        try:
            self.set_hints(phrases, short_phrases=short_phrases)
        except Exception:
            self.close()
            raise

    def set_hints(self, phrases, *, short_phrases=None):
        if self.finalized:
            raise ValueError('Cannot change hints after the stream ends.')
        if self.short is None and short_phrases is not None:
            raise ValueError('Short hints require dual Nemotron.')
        full, short = _phrases(phrases), _phrases(short_phrases)
        changed = self._replace_hints(full)
        if self.short is not None:
            changed = self.short._replace_hints(short) or changed
        return changed

    def _stream_step(self, **kwargs):
        if self.short is None:
            result = self.model.conformer_stream_step(
                **kwargs, previous_hypotheses=self.previous_hypotheses,
                previous_pred_out=self.previous_pred, return_transcription=True)
            (self.previous_pred, hypotheses, self.cache_channel, self.cache_time,
             self.cache_length, self.previous_hypotheses) = result
            self.text = hypotheses[0].text
            return
        # Mirror the pinned NeMo conformer_stream_step RNN-T path. Advance
        # the encoder cache once and decode exactly those frames twice.
        (encoded, lengths, self.cache_channel, self.cache_time,
         self.cache_length) = self.model.encoder.cache_aware_stream_step(**kwargs, bypass_pre_encode=False)
        encoded = self.model._apply_prompt_to_encoded(encoded)
        self._decode(encoded, lengths)
        self.short._decode(encoded, lengths)

    def _snapshot(self):
        return (self.text, self.short.text) if self.short is not None else self.text

    def _drain(self, final=False):
        import torch
        with torch.inference_mode(), torch.autocast('cuda', dtype=torch.bfloat16):
            return self._drain_inference(final)

    def _drain_inference(self, final=False):
        import torch
        if len(self.raw) < 512:
            return []
        features, lengths = self.buffer.preprocess_audio(self.raw)
        # n_fft=512, hop=160. This excludes the reflected right boundary of
        # live prefix STFTs; the original EOF uses the normal NeMo reflection.
        # The reference buffer uses the complete feature tensor at EOF, which
        # can include one more centered STFT frame than preprocessor lengths.
        # Omitting it can shorten the final 160 ms chunk by one feature frame.
        stable = features.size(-1) if final else min(int(lengths[0]), max(0, (len(self.raw)-256)//160+1))
        self.buffer.buffer = features[:, :, :stable]
        self.buffer.streams_length = torch.tensor([stable], device=features.device)
        updates = []
        while self.buffer.buffer_idx < stable:
            sizes = self.buffer.streaming_cfg.chunk_size
            needed = sizes[0 if self.buffer.buffer_idx == 0 else 1] if isinstance(sizes, list) else sizes
            if not final and self.buffer.buffer_idx+needed > stable:
                break
            step = self.buffer.step
            chunk = next(iter(self.buffer), None)
            if chunk is None:
                break
            data, length = chunk
            previous = self._snapshot()
            self._stream_step(
                processed_signal=data, processed_signal_length=length,
                cache_last_channel=self.cache_channel, cache_last_time=self.cache_time,
                cache_last_channel_len=self.cache_length,
                keep_all_outputs=final and self.buffer.is_buffer_empty(),
                drop_extra_pre_encoded=0 if step == 0 else self.model.encoder.streaming_cfg.drop_extra_pre_encoded)
            snapshot = self._snapshot()
            if snapshot != previous:
                updates.append(snapshot)
            self.processed_frames = min(self.buffer.buffer_idx, stable)
        return updates

    def feed(self, samples):
        if self.finalized:
            raise ValueError('Audio stream has ended')
        self.raw = np.concatenate((self.raw, samples))
        return self._drain()

    def finish(self):
        if not self.finalized:
            self._drain(final=True)
            self.finalized = True
        return self._snapshot()

    def close(self):
        try:
            super().close()
        finally:
            if self.short is not None:
                self.short.close()
