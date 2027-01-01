"""Panning, width and shared reverb."""

from __future__ import annotations

import numpy as np
from scipy.signal import oaconvolve

from .. import parallel
from . import filters


def to_stereo(audio: np.ndarray) -> np.ndarray:
    """Mono goes to both sides at -3 dB, which keeps its power. Stereo passes through."""
    return np.repeat(audio * np.sqrt(0.5), 2, axis=1) if audio.shape[1] == 1 else audio


def both_sides(audio: np.ndarray) -> np.ndarray:
    """One column standing for two identical sides becomes those two sides."""
    return np.repeat(audio, 2, axis=1) if audio.shape[1] == 1 else audio


def matched(mics: list[np.ndarray]) -> list[np.ndarray]:
    """The same number of columns for every mic, so they can be added."""
    return mics if len({m.shape[1] for m in mics}) == 1 else [both_sides(m) for m in mics]


def place(audio: np.ndarray, pan: float, width: float = 1.0) -> np.ndarray:
    """Position a signal in stereo: width scales the side signal, and pan is a constant-power balance."""
    audio = both_sides(audio)
    if width != 1:
        mid, side = audio.mean(axis=1), (audio[:, 0] - audio[:, 1]) / 2 * width
        audio = np.column_stack([mid + side, mid - side])
    if pan == 0:
        return audio
    angle = (pan + 1) * np.pi / 4
    return audio * (np.sqrt(2) * np.array([np.cos(angle), np.sin(angle)]))


def room(rate: int, room_size: float, damping: float) -> np.ndarray:
    """The sound of an invented room, two columns: a few early reflections, then a dense tail that loses its highs first.

    Random, but always the same room. A dense tail has no pitch of its own, so it cannot ring on sharp notes.
    """
    decay_s = 0.5 + 2.0 * room_size**1.5
    length = int(min(decay_s * 1.1, 2.9) * rate)
    rng = np.random.default_rng(7)
    time = np.arange(length)[:, None] / rate
    noise, tail = rng.standard_normal((length, 2)), np.zeros((length, 2))
    edges = [0, 400, 1200, 3000, 7000]
    for i, low in enumerate(edges):
        high = edges[i + 1] if i + 1 < len(edges) else None
        sos = ([filters.high_pass(rate, low, 12)] if low else []) + ([filters.low_pass(rate, high, 12)] if high else [])
        lasts = decay_s * (1 - 0.75 * damping * i / (len(edges) - 1))
        tail += filters.apply(noise, np.vstack(sos)) * 10 ** (-3 * time / lasts)
    tail *= 1 - np.exp(-time / 0.012)  # reflections take a moment to grow dense
    tail /= np.sqrt((tail**2).sum(axis=0))
    early = np.zeros((length, 2))
    for side in range(2):
        at = (rng.uniform(0.004, 0.02 + 0.06 * room_size, 9) * rate).astype(int)
        early[at, side] += rng.choice([-1, 1], 9) * np.exp(-at / rate / 0.03)
    early = filters.apply(early, filters.low_pass(rate, 7000, 12))
    return tail + 0.5 * early / np.sqrt((early**2).sum(axis=0))


def reverb(send: np.ndarray, rate: int, room_size: float, damping: float, predelay_ms: float) -> np.ndarray:
    """Fully wet stereo reverb, delayed by the pre-delay, the same length as the send."""
    parallel.check()
    delay = int(round(predelay_ms * 0.001 * rate))
    across = 0.7 * send + 0.3 * send[:, ::-1]  # a sound on one side is heard from the whole room
    wet = np.zeros_like(send)
    wet[delay:] = oaconvolve(across, room(rate, room_size, damping), axes=0)[: send.shape[0] - delay]
    parallel.check()
    return wet
