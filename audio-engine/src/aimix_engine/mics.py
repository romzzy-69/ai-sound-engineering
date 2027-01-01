"""How recordings relate: same performance or not, arrival time, and what happens when they are added."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
import soxr
from scipy.fft import rfft
from scipy.signal import butter, sosfilt

from . import parallel

SAME_PERFORMANCE = 0.15  # unrelated parts measure about 0.01-0.05, mics on one instrument 0.2 or more
COMPARE_RATE = 16000  # enough for the range compared, and much quicker than the full rate
COMPARE_SIZE = 5944  # 0.37 s
MOST_MOMENTS = 800  # about 14 MB for each recording
HEARD_HZ = (100, 6000)
BANDS = {"lows": (80, 250), "low mids": (250, 700), "mids": (700, 2000)}


@dataclass(frozen=True)
class Relation:
    coherence: float  # 0 = unrelated, 1 = the same signal
    delay_ms: float  # how much later the second recording arrives
    chance: float = 0.0  # what unrelated recordings of this length show by luck

    def above(self, limit: float) -> bool:
        return self.coherence > max(limit, 2.5 * self.chance)

    @property
    def same_performance(self) -> bool:
        return self.above(SAME_PERFORMANCE)


class Fingerprint:
    """What comparing recordings needs from one of them, worked out once however many it is compared with."""

    def __init__(self, audio: np.ndarray, rate: int) -> None:
        parallel.check()
        mono = audio.mean(axis=1, dtype=np.float32) if audio.shape[1] > 1 else audio[:, 0].astype(np.float32)
        self.audio = soxr.resample(mono, rate, COMPARE_RATE, quality="HQ") if rate != COMPARE_RATE else mono
        self._size, self._spectra = 0, None
        self._lock = threading.Lock()

    def hop(self, size: int) -> int:
        """Long songs are sampled, not read in full. Doubling keeps the grids of any two recordings compatible."""
        quarter = size // 4
        return quarter * 2 ** max(0, int(np.ceil(np.log2(max(1, self.audio.size) / (quarter * MOST_MOMENTS)))))

    def spectra(self, size: int) -> np.ndarray:
        """Spectrum of each moment, from 100 Hz to 6 kHz."""
        with self._lock:
            if self._size != size:
                parallel.check()
                low, high = (int(f * size / COMPARE_RATE) + 1 for f in HEARD_HZ)
                moments = np.lib.stride_tricks.sliding_window_view(self.audio, size)[:: self.hop(size)]
                window = np.hanning(size + 1)[:-1].astype(np.float32)
                out = np.empty((len(moments), high - low), np.complex64)
                for i in range(0, len(moments), 64):
                    block = moments[i : i + 64]
                    out[i : i + 64] = rfft((block - block.mean(axis=1, keepdims=True)) * window, axis=1)[:, low:high]
                self._size, self._spectra = size, out
            return self._spectra


def compare(a: Fingerprint, b: Fingerprint, reach_ms: float = 30.0) -> Relation:
    """Compare two recordings frequency by frequency.

    Plain correlation is misleading on sustained notes, where half a cycle looks like inverted
    polarity. Averaged coherence weighs every frequency equally, so it does not have that problem.
    """
    parallel.check()
    size = min(COMPARE_SIZE, min(a.audio.size, b.audio.size) // 8)
    if size < 100:
        return Relation(0.0, 0.0)
    hop = max(a.hop(size), b.hop(size))
    x, y = (f.spectra(size)[:: hop // f.hop(size)] for f in (a, b))
    count = min(len(x), len(y))
    x, y = x[:count], y[:count]
    cross = np.einsum("ij,ij->j", x.conj(), y)
    power = np.sqrt(np.einsum("ij,ij->j", x.conj(), x).real * np.einsum("ij,ij->j", y.conj(), y).real)
    if power.max(initial=0) <= 1e-12:
        return Relation(0.0, 0.0)
    band = power > power.max() * 1e-9
    coherence = np.where(band, cross / np.maximum(power, 1e-30), 0)
    full = np.zeros(size // 2 + 1, complex)
    low = int(HEARD_HZ[0] * size / COMPARE_RATE) + 1
    full[low : low + coherence.size] = coherence
    response = np.fft.irfft(full, size * 4)
    reach = int(min(reach_ms * 0.001 * COMPARE_RATE * 4, size))
    near = np.concatenate([response[-reach:], response[: reach + 1]])
    return Relation(float((np.abs(coherence[band]) ** 2).mean()),
                    float((np.argmax(np.abs(near)) - reach) / (4 * COMPARE_RATE) * 1000),
                    size / (count * min(hop, size)))


def relate(a: np.ndarray, b: np.ndarray, rate: int) -> Relation:
    return compare(Fingerprint(a, rate), Fingerprint(b, rate))


def interaction_db(main: np.ndarray, other: np.ndarray, rate: int) -> dict[str, float]:
    """Level of the sum against the two parts taken separately, per band. Negative means they cancel."""
    parallel.check()
    out = {}
    for name, edges in BANDS.items():
        parallel.check()
        sos = butter(4, edges, "bandpass", fs=rate, output="sos")
        x, y = sosfilt(sos, main.mean(axis=1)), sosfilt(sos, other.mean(axis=1))
        apart = x @ x + y @ y
        out[name] = float(10 * np.log10(max((x + y) @ (x + y), 1e-20) / apart)) if apart > 1e-15 else 0.0
    return out
