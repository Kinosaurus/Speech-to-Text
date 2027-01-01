"""Causal speech-pause scheduler for Pasketti-Phonetic.

Silero v5 ships with the project's pinned faster-whisper package. The
encoder maps independent 32 ms frames with 4 ms of past context. The
decoder carries state within a single recording. No padding or EOF flush.
"""
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

import numpy as np

RATE = 16_000
PACKET = 1280

FRAME = 512
CONTEXT = 64
QUIET = RATE // 5
MIN_BURST = 4
STARTUP = RATE * 4 // 5


@lru_cache(maxsize=1)
def sessions():
    import onnxruntime as ort

    package = find_spec('faster_whisper')
    if package is None or not package.origin:
        raise RuntimeError('Install the pinned faster-whisper package in requirements-asr.txt')
    assets = Path(package.origin).parent / 'assets'
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    return tuple(ort.InferenceSession(str(assets / f'silero_{part}_v5.onnx'), options,
                                      providers=['CPUExecutionProvider'])
                 for part in ('encoder', 'decoder'))


class SpeechStream:
    """Consume arbitrary PCM16 chunks, returning only complete 512-sample scores."""

    def __init__(self):
        self.encoder, self.decoder = sessions()
        self.state = np.zeros((2, 1, 128), np.float32)
        self.tail = np.zeros(CONTEXT, np.float32)

    def feed(self, pcm):
        block = np.frombuffer(pcm, '<i2').astype(np.float32) / 32768.
        signal = np.concatenate((self.tail, block))
        count = (len(signal) - CONTEXT) // FRAME
        self.tail = signal[count * FRAME:].copy()
        if not count:
            return []
        # Batch only independent encoder calls. At frame k the last sample
        # visible to the encoder is the end of frame k.
        windows = np.lib.stride_tricks.sliding_window_view(signal, FRAME + CONTEXT)[::FRAME]
        encoded, = self.encoder.run(None, {'input': np.ascontiguousarray(windows)})
        scores = []
        for features in encoded:
            prob, self.state = self.decoder.run(
                None, {'input': features.reshape(1, 128), 'state': self.state})
            scores.append(float(prob.item()))
        return scores


class SpeechClock:
    """One pause after a sustained burst, checked on the existing packet clock."""

    def __init__(self):
        self.voiced = False
        self.burst = 0
        self.last_voice = None
        self.frames = 0

    def tick(self, stop, scores):
        if stop % PACKET or self.frames + len(scores) != stop // FRAME:
            raise ValueError('VAD frames must agree with the audio clock')
        for probability in scores:
            if not 0 <= probability <= 1:
                raise ValueError('Invalid speech probability')
            self.frames += 1
            self.voiced = probability >= (.35 if self.voiced else .5)
            if self.voiced:
                self.burst += 1
                if self.burst >= MIN_BURST or self.last_voice is not None:
                    self.last_voice = self.frames * FRAME
            else:
                self.burst = 0
        if (self.last_voice is not None and stop - self.last_voice >= QUIET
                and stop >= STARTUP):
            self.last_voice = None
            return True
        return False
