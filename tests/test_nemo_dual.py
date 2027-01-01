"""CPU tests for the live Nemotron protocol and independent decoder state."""
import json
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from books_to_life.cli.run_nemo_server import handle_connection
from books_to_life.runtime.nemotron import NemotronSession


class NemotronProtocolTests(unittest.TestCase):
    def connect(self, session, packets=(), *, mode='dual', backend='nemotron', **hints):
        socket = Mock()
        socket.recv.return_value = json.dumps(dict(uid='test', model=backend, nemotron_mode=mode, **hints))
        socket.__iter__ = Mock(return_value=iter(packets))
        factory = Mock(return_value=session)
        lock = threading.Lock()
        with patch('traceback.print_exc'):
            handle_connection(socket, factory, lock, backend=backend)
        self.assertFalse(lock.locked())
        if factory.called:
            factory.assert_called_once_with(nemotron_mode=mode)
            session.close.assert_called_once()
        return [json.loads(item.args[0]) for item in socket.send.call_args_list]

    def test_paired_snapshots_and_audio_clock_in_long_packet(self):
        session = Mock(configuration=dict(nemotron_mode='dual', boost=1.3, short_boost=1.0))
        session.feed.side_effect = [[('one', '')], [('one', 'won')], [('one two', 'won two')], []]
        session.finish.return_value = ('one two', 'won two')
        audio = np.zeros(4000, dtype='<f4').tobytes()
        messages = self.connect(session, [audio, b'END_OF_AUDIO'], hotwords='one two', short_hotwords='one')
        session.set_hints.assert_called_once_with('one two', short_phrases='one')
        self.assertEqual([len(item.args[0]) for item in session.feed.call_args_list], [1280, 1280, 1280, 160])
        self.assertEqual(messages[0], dict(uid='test', message='SERVER_READY', backend='nemotron',
                                           nemotron_mode='dual', boost=1.3, short_boost=1.0))
        updates = [m for m in messages if 'segments' in m]
        self.assertEqual([m['nemo_changed'] for m in updates],
                         [[True, False], [False, True], [True, True], [False, False]])
        self.assertEqual([m['segments'][0]['text'] for m in updates], ['one', 'one', 'one two', 'one two'])
        self.assertEqual([m['short_segments'][0]['text'] for m in updates], ['', 'won', 'won two', 'won two'])
        for key in ('segments', 'short_segments'):
            self.assertEqual([m[key][0]['end'] for m in updates], [.08, .16, .24, .25])
            self.assertEqual([m[key][0]['completed'] for m in updates], [False, False, False, True])
        self.assertEqual(messages[-1]['message'], 'STREAM_DONE')

    def test_original_without_hints_for_panel_probe(self):
        session = Mock(configuration=dict(nemotron_mode='original', boost=1.3))
        session.finish.return_value = 'one'
        messages = self.connect(session, [b'END_OF_AUDIO'], mode='original')
        self.assertEqual(messages[0]['nemotron_mode'], 'original')
        self.assertEqual(messages[0]['boost'], 1.3)
        session.set_hints.assert_called_once_with(None)
        self.assertEqual(messages[-2]['segments'][0]['text'], 'one')
        self.assertNotIn('short_segments', messages[-2])
        self.assertNotIn('nemo_changed', messages[-2])

    def test_context_revision_consumed_only_after_both_sets_validate(self):
        session = Mock()
        control = dict(type='book_context', revision=1, hotwords='three four')
        packets = [json.dumps(control)]
        packets.extend(json.dumps(dict(control, short_hotwords=value))
                       for value in (['three'], 'x' * 201, None, 'stale'))
        messages = self.connect(session, packets, hotwords='one two', short_hotwords='two')
        self.assertEqual(session.set_hints.call_args_list,
                         [call('one two', short_phrases='two'), call('three four', short_phrases=None)])
        self.assertEqual([m['revision'] for m in messages if m.get('type') == 'book_context_ack'], [1])
        self.assertEqual(sum(m.get('status') == 'WARNING' for m in messages), 4)

    def test_reject_invalid_modes_and_incomplete_hint_pair_before_factory(self):
        for options in [dict(mode='unknown'), dict(mode=None), dict(backend='parakeet-nemo'),
                        dict(hotwords='missing short'), dict(mode='original', short_hotwords='short')]:
            with self.subTest(options=options):
                session = Mock()
                messages = self.connect(session, **options)
                self.assertEqual(messages[0]['status'], 'ERROR')
                session.set_hints.assert_not_called()

    def test_failed_graph_replacement_stops_both_decoders(self):
        session = Mock()
        session.set_hints.side_effect = [True, RuntimeError('graph failed')]
        update = json.dumps(dict(type='book_context', revision=1, hotwords='one two', short_hotwords='two'))
        messages = self.connect(session, [update, b'END_OF_AUDIO'])
        self.assertEqual(messages[-1]['status'], 'ERROR')
        self.assertFalse(any(m.get('type') == 'book_context_ack' for m in messages))
        session.finish.assert_not_called()


class NemotronDecoderTests(unittest.TestCase):
    def setUp(self):
        self.model = Mock()
        self.model.encoder.get_initial_cache_state.return_value = (object(), object(), object())
        self.request = Mock()
        prefix = 'nemo.collections.asr.parts.'
        modules = {
            prefix + 'utils.streaming_utils': SimpleNamespace(CacheAwareStreamingAudioBuffer=Mock()),
            prefix + 'context_biasing.biasing_multi_model': SimpleNamespace(BiasingRequestItemConfig=self.request),
            prefix + 'context_biasing.boosting_graph_batched': SimpleNamespace(BoostingTreeModelConfig=Mock()),
            prefix + 'utils.rnnt_utils': SimpleNamespace(Hypothesis=SimpleNamespace(
                empty_with_biasing_cfg=lambda cfg: SimpleNamespace(dec_state=None, biasing_cfg=cfg))),
        }
        patcher = patch.dict(sys.modules, modules)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_dual_reuses_encoder_output_with_independent_predictor_states(self):
        session = NemotronSession(self.model, nemotron_mode='dual')
        self.assertEqual(session.configuration, dict(chunk_ms=160, att_context=[70, 1], boost=1.3,
                                                     nemotron_mode='dual', short_boost=1.0))
        encode = self.model.encoder.cache_aware_stream_step
        encode.return_value = (object(), object(), object(), object(), object())
        decode = self.model.decoding.rnnt_decoder_predictions_tensor
        states = [[SimpleNamespace(text=t)] for t in ('a', 'the', 'a cat', 'the cat')]
        decode.side_effect = states
        for _ in range(2):
            session._stream_step(processed_signal=object(), processed_signal_length=object())
        self.assertEqual(encode.call_count, 2)
        self.assertEqual(decode.call_count, 4)
        for item in decode.call_args_list:
            self.assertIs(item.kwargs['encoder_output'], self.model._apply_prompt_to_encoded.return_value)
            self.assertIs(item.kwargs['encoded_lengths'], encode.return_value[1])
        self.assertIs(decode.call_args_list[2].kwargs['partial_hypotheses'], states[0])
        self.assertIs(decode.call_args_list[3].kwargs['partial_hypotheses'], states[1])
        self.assertEqual(session._snapshot(), ('a cat', 'the cat'))

    def test_original_preserves_single_stream_and_legacy_preserves_boost(self):
        session = NemotronSession(self.model, nemotron_mode='original', boost=.7)
        self.assertEqual(session.configuration['boost'], 1.3)
        self.model.conformer_stream_step.return_value = (None, [SimpleNamespace(text='a cat')], 1, 2, 3, [])
        session._stream_step()
        self.assertEqual(session._snapshot(), 'a cat')
        self.model.encoder.cache_aware_stream_step.assert_not_called()
        legacy = NemotronSession(self.model, chunk_ms=560, boost=.7)
        self.assertEqual(legacy.configuration, dict(chunk_ms=560, att_context=[70, 6], boost=.7))
        with self.assertRaises(ValueError):
            NemotronSession(self.model, nemotron_mode='dual', chunk_ms=560)

    def test_graph_ownership_and_cleanup(self):
        full, short, new = Mock(), Mock(), Mock()
        self.request.side_effect = [full, short, new]
        session = NemotronSession(self.model, nemotron_mode='dual', phrases='one two', short_phrases='one')
        self.assertEqual([item.kwargs['boosting_model_alpha'] for item in self.request.call_args_list], [1.3, 1.0])
        self.assertIs(session.previous_hypotheses[0].biasing_cfg, full)
        self.assertIs(session.short.previous_hypotheses[0].biasing_cfg, short)
        session.set_hints('three four', short_phrases='one')
        self.assertIs(session.previous_hypotheses[0].biasing_cfg, new)
        full.remove_from_multi_model.assert_called_once()
        short.remove_from_multi_model.assert_not_called()
        new.remove_from_multi_model.side_effect = RuntimeError('cleanup failed')
        with self.assertRaises(RuntimeError):
            session.close()
        short.remove_from_multi_model.assert_called_once()

    def test_constructor_releases_primary_graph_on_short_failure(self):
        full = Mock()
        self.request.side_effect = [full, RuntimeError('could not build short graph')]
        with self.assertRaises(RuntimeError):
            NemotronSession(self.model, nemotron_mode='dual', phrases='one two', short_phrases='one')
        full.remove_from_multi_model.assert_called_once()


if __name__ == '__main__':
    unittest.main()
