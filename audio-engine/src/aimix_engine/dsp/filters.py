"""Equaliser filters as second-order sections (RBJ cookbook and Butterworth)."""

from __future__ import annotations

import numpy as np
from scipy.signal import butter, sosfilt

from .. import parallel


def _section(b0, b1, b2, a0, a1, a2) -> np.ndarray:
    return np.array([[b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0]])


def bell(rate: int, freq: float, gain_db: float, q: float) -> np.ndarray:
    a = 10 ** (gain_db / 40)
    w = 2 * np.pi * freq / rate
    alpha, cos = np.sin(w) / (2 * q), np.cos(w)
    return _section(1 + alpha * a, -2 * cos, 1 - alpha * a, 1 + alpha / a, -2 * cos, 1 - alpha / a)


def shelf(rate: int, freq: float, gain_db: float, high: bool) -> np.ndarray:
    a = 10 ** (gain_db / 40)
    w = 2 * np.pi * freq / rate
    cos = np.cos(w) * (-1 if high else 1)  # the high shelf mirrors the low shelf
    s = 2 * np.sqrt(a) * np.sin(w) / np.sqrt(2)
    b = (a * ((a + 1) - (a - 1) * cos + s), 2 * a * ((a - 1) - (a + 1) * cos), a * ((a + 1) - (a - 1) * cos - s))
    d = ((a + 1) + (a - 1) * cos + s, -2 * ((a - 1) + (a + 1) * cos), (a + 1) + (a - 1) * cos - s)
    sign = -1 if high else 1
    return _section(b[0], sign * b[1], b[2], d[0], sign * d[1], d[2])


def high_pass(rate: int, freq: float, slope_db: int) -> np.ndarray:
    return butter(slope_db // 6, freq, "highpass", fs=rate, output="sos")


def low_pass(rate: int, freq: float, slope_db: int) -> np.ndarray:
    return butter(slope_db // 6, freq, "lowpass", fs=rate, output="sos")


def apply(audio: np.ndarray, sos: np.ndarray) -> np.ndarray:
    parallel.check()
    return sosfilt(sos, audio, axis=0)
