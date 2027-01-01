"""Compressor and look-ahead true-peak limiter.

Both are stereo-linked, so gain changes never move the stereo image, and both
add no delay, so tracks stay aligned.
"""

from __future__ import annotations

import numpy as np
from numba import njit
from scipy.ndimage import gaussian_filter1d, minimum_filter1d, uniform_filter1d
from scipy.signal import sosfilt

from .. import parallel
from . import filters
from .levels import linked_peak, true_peak_envelope


@njit(cache=True, nogil=True)
def _compressor_gain_db(level, rate, threshold, ratio, knee, attack_ms, release_ms):
    attack = np.exp(-1.0 / (attack_ms * 0.001 * rate))
    release = np.exp(-1.0 / (release_ms * 0.001 * rate))
    slope = 1.0 / ratio - 1.0
    out = np.empty(level.size)
    gain = 0.0
    for i in range(level.size):
        over = 20.0 * np.log10(max(level[i], 1e-9)) - threshold
        if over <= -knee / 2:
            target = 0.0
        elif over < knee / 2:
            target = slope * (over + knee / 2) ** 2 / (2 * knee)
        else:
            target = slope * over
        coef = attack if target < gain else release
        gain = target + coef * (gain - target)
        out[i] = gain
    return out


def compressor_gain_db(audio, rate, *, threshold_db, ratio, knee_db, attack_ms, release_ms, sidechain_hpf_hz=None):
    """Gain reduction in dB (zero or negative) for every sample."""
    parallel.check()
    key = audio
    if sidechain_hpf_hz:
        key = sosfilt(filters.high_pass(rate, sidechain_hpf_hz, 12), audio, axis=0)
    level = linked_peak(key)
    return _compressor_gain_db(level, float(rate), float(threshold_db), float(ratio), float(max(knee_db, 1e-6)),
                               float(attack_ms), float(release_ms))


def _spread(frames: np.ndarray, size: int, length: int) -> np.ndarray:
    """One value per frame, drawn as a smooth line through every sample."""
    return np.interp(np.arange(length), (np.arange(frames.size) + 0.5) * size, frames)


def gaps_gain_db(length: int, rate: int, playing_s, reduce_db: float, fade_in_s=0.06, fade_out_s=0.25) -> np.ndarray:
    """Zero while playing and `-reduce_db` between, with fades that lie outside the playing."""
    times, gains = [0.0], [0.0 if playing_s[0][0] <= fade_in_s else -reduce_db]
    for i, (start, stop) in enumerate(playing_s):
        before = playing_s[i - 1][1] if i else None
        if before is not None and start - before < fade_in_s + fade_out_s:
            continue  # too short a rest to touch
        if before is not None:
            times += [before, before + fade_out_s]
            gains += [0.0, -reduce_db]
        if start > fade_in_s:
            times += [start - fade_in_s, start]
            gains += [-reduce_db, 0.0]
    times += [playing_s[-1][1], playing_s[-1][1] + fade_out_s]
    gains += [0.0, -reduce_db]
    return np.interp(np.arange(length) / rate, times, gains)


def ride_gain_db(audio, rate, *, level_db, floor_db, amount, range_db, frame_s=0.05, seconds=0.9) -> np.ndarray:
    """Slow gain towards `level_db`. Looks both ways, so it is already there when a phrase begins."""
    parallel.check()
    size = max(1, int(frame_s * rate))
    count = max(1, audio.shape[0] // size)
    frames = audio[: count * size].reshape(count, -1)
    power = (frames**2).mean(axis=1)
    playing = (power > 10 ** (floor_db / 10)).astype(float)
    near = gaussian_filter1d(playing, seconds / frame_s, mode="constant")
    known = near > 0.05
    if not known.any():
        return np.zeros(audio.shape[0])
    level = 10 * np.log10(np.maximum(gaussian_filter1d(power * playing, seconds / frame_s, mode="constant")[known] / near[known], 1e-12))
    gain = np.clip(amount * (level_db - level), -range_db, range_db)
    at = np.flatnonzero(known)
    return _spread(gaussian_filter1d(np.interp(np.arange(count), at, gain), 0.15 / frame_s, mode="nearest"), size, audio.shape[0])


def de_esser(audio, rate, *, freq_hz, threshold_db, max_db) -> tuple[np.ndarray, np.ndarray]:
    """The sections of the top-end filter, and its linear gain at every sample."""
    sos = filters.high_pass(rate, freq_hz, 12)
    gain = compressor_gain_db(filters.apply(audio, sos), rate, threshold_db=threshold_db, ratio=5, knee_db=4, attack_ms=1, release_ms=45)
    return sos, 10 ** (np.maximum(gain, -max_db) / 20)


@njit(cache=True, nogil=True)
def _release(gain, coef):
    out = np.empty(gain.size)
    g = 1.0
    for i in range(gain.size):
        g = gain[i] if gain[i] < g else gain[i] + coef * (g - gain[i])
        out[i] = g
    return out


def limiter_gain(envelope: np.ndarray, rate: int, ceiling: float, release_ms: float, lookahead_ms: float = 3.0):
    """Linear gain that holds a true-peak envelope under `ceiling`.

    The minimum filter reaches as far as the smoothing filter does, so every value being
    averaged is already low enough for the sample in the middle. Smoothing cannot overshoot.
    """
    parallel.check()
    size = 2 * max(1, int(lookahead_ms * 0.0005 * rate)) + 1
    needed = np.minimum(1.0, ceiling / np.maximum(envelope, 1e-12))
    held = minimum_filter1d(needed, size, mode="nearest")
    released = _release(held, float(np.exp(-1.0 / (release_ms * 0.001 * rate))))
    return uniform_filter1d(released, size, mode="nearest")


def limit(audio: np.ndarray, rate: int, ceiling_db: float, release_ms: float) -> np.ndarray:
    gain = limiter_gain(true_peak_envelope(audio), rate, 10 ** (ceiling_db / 20), release_ms)
    return audio * gain[:, None]
