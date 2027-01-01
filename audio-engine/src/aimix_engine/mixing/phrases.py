"""Finds when a voice really sings, even when its microphone hears the rest of the band."""

from __future__ import annotations

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.optimize import nnls

from .. import parallel
from ..dsp import filters

FRAME_S = 0.05
VOICE_HZ = (300.0, 3500.0)
CLEARLY_DB = 20.0
LEAK_BELOW_DB = 8.0  # sound leaking in is never taken to be closer than this to the singer's own loud notes


def voice_power(audio: np.ndarray, rate: int) -> np.ndarray:
    """Power in the range of a voice, frame by frame."""
    sos = np.vstack([filters.high_pass(rate, VOICE_HZ[0], 24), filters.low_pass(rate, VOICE_HZ[1], 24)])
    heard, size = filters.apply(audio, sos), int(FRAME_S * rate)
    count = heard.shape[0] // size
    return (heard[: count * size].reshape(count, -1) ** 2).mean(axis=1)


def only(audio: np.ndarray, rate: int, spans: list[tuple[float, float]]) -> np.ndarray:
    """Just the phrases, one after another. For measuring, never for listening."""
    return np.concatenate([audio[int(a * rate) : int(b * rate)] for a, b in spans])


def _split(values: np.ndarray) -> tuple[float, float, float, float]:
    """The best dividing line between two groups, both averages, and how much of the variety the split explains."""
    values = np.sort(values)
    n, total = values.size, np.concatenate([[0.0], np.cumsum(values)])
    below = np.searchsorted(values, np.linspace(*np.percentile(values, [1, 99]), 200))
    below = below[(below > n * 0.02) & (below < n * 0.98)]
    if not below.size or values.var() < 1e-9:
        return 0.0, 0.0, 0.0, 0.0
    low, high = total[below] / below, (total[-1] - total[below]) / (n - below)
    between = below * (n - below) * (high - low) ** 2
    best = int(np.argmax(between))
    return float(values[below[best]]), float(low[best]), float(high[best]), float(between[best] / n**2 / values.var())


def singing(mine: np.ndarray, others: np.ndarray) -> list[tuple[float, float]] | None:
    """When this voice sings, in seconds, or None when that is not clear enough to act on.

    `others` has one column per other microphone. Sound leaking in follows them, and steady noise follows nothing, so a
    mix of the two predicts what this microphone hears while its singer rests. Singing is what stands above that.
    Two people who always sing together also follow each other, so a loud moment never counts as leakage. Mistakes then
    leave a microphone open, which is harmless, rather than turn a singer down.
    """
    parallel.check()
    if mine.size < 100 or mine.max() <= 0:
        return None
    mine = mine / mine.max() + 1e-12  # so that digital silence has a level too
    level = others.max(axis=0, initial=0.0)
    leaks = np.column_stack([others[:, level > 0] / level[level > 0], np.full(mine.size, 1e-3)])
    most = np.percentile(mine, 98) * 10 ** (-LEAK_BELOW_DB / 10)
    could_rest = mine < most
    if could_rest.sum() < 20:
        return None
    resting = could_rest
    for _ in range(8):
        weight = 1 / mine[resting]
        amounts, _rest = nnls(leaks[resting] * weight[:, None], np.ones(int(resting.sum())))
        above = 10 * np.log10(mine / np.clip(leaks @ amounts, 1e-13, most))
        now = could_rest & (above < np.percentile(above, 40) + 3)
        if (now == resting).all() or now.sum() < 20:
            break
        resting = now
    above = uniform_filter1d(np.minimum(above, CLEARLY_DB), 5)  # beyond that it is no clearer, only quieter in between
    line, low, high, clear = _split(above)
    share = float((above > line).mean())
    if high - low < 8 or clear < 0.75 or abs(low) > 6 or not 0.02 < share < 0.95:
        return None

    # A phrase begins at a clear note and reaches to where the voice fades into the rest.
    own = ~could_rest
    loud, soft = own | (above > line), own | (above > low + 0.35 * (high - low))
    edges = np.flatnonzero(np.diff(np.concatenate([[0], soft.view(np.int8), [0]])))
    spans: list[tuple[float, float]] = []
    for start, stop in zip(edges[::2], edges[1::2], strict=True):
        if loud[start:stop].sum() * FRAME_S < 0.15:
            continue  # a knock, not a phrase
        begin, end = max(0.0, start * FRAME_S - 0.15), stop * FRAME_S + 0.3
        if spans and begin - spans[-1][1] < 0.6:
            spans[-1] = (spans[-1][0], end)
        else:
            spans.append((begin, end))
    return [(round(float(a), 2), round(float(b), 2)) for a, b in spans] or None
