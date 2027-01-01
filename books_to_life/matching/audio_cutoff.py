"""Sustained level changes around a proposed ending in 16 kHz audio."""

from functools import lru_cache

import numpy as np


RATE = 16_000
STEP = RATE // 100  # 10 ms


@lru_cache(maxsize=1)
def _high_pass():
    from scipy.signal import butter
    return butter(2, 1000, fs=RATE, btype='high', output='sos')


def sustained_drop(samples, peak):
    """Find the strongest sustained transition within 100 ms of a letter.

    Compare the quietest of four 10 ms frames before the transition with
    the loudest of four after. An isolated spike or brief dip cannot qualify.
    """
    from scipy.signal import sosfilt
    cuts = peak + np.arange(-100, 101) * (RATE // 1000)
    cuts = cuts[(cuts >= 5 * STEP) & (cuts + 4 * STEP <= len(samples))]
    if not len(cuts):
        return 0., 0.
    left = cuts[0] - 5 * STEP
    wave = samples[left:cuts[-1] + 4 * STEP]
    signals = np.stack([wave, sosfilt(_high_pass(), wave)])
    sums = np.c_[np.zeros(2), np.cumsum(signals ** 2, axis=1, dtype=np.float64)]
    bounds = cuts[:, None] - left + STEP * np.arange(-4, 5)
    db = 10 * np.log10(np.diff(sums[:, bounds], axis=-1) / STEP + 1e-7)
    contrast = db[:, :, :4].min(axis=-1) - db[:, :, 4:].max(axis=-1)
    return tuple(contrast.max(axis=1))
