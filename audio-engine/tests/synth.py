"""Synthetic plucked strings for technical tests. They say nothing about how real music sounds."""

from functools import lru_cache

import numpy as np
from scipy.signal import butter, lfilter, sosfilt


def pluck(freq, seconds, rate, rng, decay=0.996):
    period = int(round(rate / freq))
    burst = np.zeros(int(seconds * rate))
    burst[:period] = rng.uniform(-1, 1, period)
    return lfilter([1.0], np.concatenate([[1.0], np.zeros(period - 1), [-decay / 2, -decay / 2]]), burst)


def part(notes, seconds, rate, seed, step_s, drive=1.0, start_s=0.0):
    rng = np.random.default_rng(seed)
    out = np.zeros(int(seconds * rate))
    for i, t in enumerate(np.arange(start_s, seconds - 0.3, step_s)):
        at = int(t * rate)
        for freq in notes[i % len(notes)]:
            note = pluck(freq, min(2.0, seconds - t), rate, rng) * rng.uniform(0.5, 1.0)
            out[at : at + note.size] += note[: out.size - at]
    out = np.tanh(out * drive)
    out = sosfilt(butter(4, 5500, fs=rate, output="sos"), out)
    return (out / np.abs(out).max() * 0.5)[:, None]


@lru_cache
def rhythm(seconds=10.0, rate=48000, seed=1):
    return part([(82.4, 123.5, 164.8), (110, 164.8, 220), (98, 146.8, 196)], seconds, rate, seed, 0.5, drive=3)


@lru_cache
def lead(seconds=10.0, rate=48000, seed=2, start_s=1.0):
    return part([(329.6,), (392,), (440,), (587.3,)], seconds, rate, seed, 0.35, drive=1.5, start_s=start_s)
