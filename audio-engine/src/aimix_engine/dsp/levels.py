"""Level measurement: true peak, ITU-R BS.1770 loudness and EBU Tech 3342 range."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy.signal import resample_poly, sosfilt

from .. import parallel

SILENCE_DB = -120.0


def to_db(value: float) -> float:
    return float(20 * np.log10(max(value, 1e-6)))


def linked_peak(audio: np.ndarray) -> np.ndarray:
    """Loudest channel at each sample. Much faster than max(axis=1) on two columns."""
    parallel.check()
    out = np.abs(audio[:, 0])
    for channel in range(1, audio.shape[1]):
        np.maximum(out, np.abs(audio[:, channel]), out=out)
    return out


def channel_power(audio: np.ndarray) -> np.ndarray:
    """Power at each sample, summed over channels."""
    return np.einsum("ij,ij->i", audio, audio)


def sample_peak_db(audio: np.ndarray) -> float:
    return to_db(np.abs(audio).max(initial=0.0))


def true_peak_envelope(audio: np.ndarray, chunk: int = 1 << 18, pad: int = 64) -> np.ndarray:
    """Per-sample peak across channels, including peaks between samples (4x oversampled).

    Works in overlapping chunks, which keeps memory use low and lets threads share the work.
    The result does not depend on the number of threads.
    """
    parallel.check()
    n = audio.shape[0]
    out = np.empty(n)

    def measure(start: int) -> None:
        stop = min(start + chunk, n)
        lo, hi = max(0, start - pad), min(n, stop + pad)
        fine = linked_peak(resample_poly(audio[lo:hi], 4, 1, axis=0))
        over = np.maximum(np.maximum(fine[0::4], fine[1::4]), np.maximum(fine[2::4], fine[3::4]))
        out[start:stop] = over[start - lo : stop - lo]

    with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        list(pool.map(measure, range(0, n, chunk)))
    return np.maximum(out, linked_peak(audio))


def true_peak_db(audio: np.ndarray) -> float:
    return to_db(true_peak_envelope(audio).max(initial=0.0))


def k_weight(audio: np.ndarray, rate: int) -> np.ndarray:
    parallel.check()
    k, q = np.tan(np.pi * 1681.974450955533 / rate), 0.7071752369554196
    vh = 10 ** (3.999843853973347 / 20)
    vb = vh**0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf = [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0,
             1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    k, q = np.tan(np.pi * 38.13547087602444 / rate), 0.5003270373238773
    a0 = 1 + k / q + k * k
    high_pass = [1.0, -2.0, 1.0, 1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    return sosfilt(np.array([shelf, high_pass]), audio, axis=0)


def window_loudness(audio: np.ndarray, rate: int, window_s: float = 0.4, hop_s: float = 0.1) -> np.ndarray:
    """Ungated loudness of each sliding window, in LUFS."""
    if audio.shape[0] < int(round(window_s * rate)):
        return np.empty(0)
    return _power_loudness(channel_power(k_weight(audio, rate)), rate, window_s, hop_s)


def _power_loudness(power: np.ndarray, rate: int, window_s: float, hop_s: float) -> np.ndarray:
    parallel.check()
    window, hop = int(round(window_s * rate)), int(round(hop_s * rate))
    total = np.concatenate([[0.0], np.cumsum(power)])
    starts = np.arange(0, power.size - window + 1, hop)
    mean = np.maximum((total[starts + window] - total[starts]) / window, 1e-15)
    return -0.691 + 10 * np.log10(mean)


def _mean_loudness(blocks: np.ndarray) -> float:
    return float(-0.691 + 10 * np.log10(np.mean(10 ** ((blocks + 0.691) / 10))))


def integrated_loudness(audio: np.ndarray, rate: int) -> float | None:
    """Gated integrated loudness in LUFS, or None when too short or silent."""
    return _gated(window_loudness(audio, rate))


def weighted_power_loudness(power: np.ndarray, rate: int) -> float | None:
    """Integrated loudness from K-weighted power, for trying many gains without filtering again."""
    return _gated(_power_loudness(power, rate, 0.4, 0.1))


def _gated(blocks: np.ndarray) -> float | None:
    blocks = blocks[blocks > -70]
    if blocks.size == 0:
        return None
    return _mean_loudness(blocks[blocks > _mean_loudness(blocks) - 10])


def loudness_range(audio: np.ndarray, rate: int) -> float | None:
    """Loudness range in LU, or None when there is too little audio."""
    blocks = window_loudness(audio, rate, window_s=3.0)
    blocks = blocks[blocks > -70]
    if blocks.size < 10:
        return None
    blocks = blocks[blocks > _mean_loudness(blocks) - 20]
    low, high = np.percentile(blocks, [10, 95])
    return float(high - low)
