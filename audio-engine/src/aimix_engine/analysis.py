"""Measurements that the mixing decisions are based on, and warnings for the user."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
from scipy.signal import welch

from . import parallel
from .dsp import levels

THIRD_OCTAVES = 1000.0 * 2.0 ** (np.arange(-15, 13) / 3)  # 31 Hz to 16 kHz


@dataclass(frozen=True)
class TrackAnalysis:
    sample_peak_db: float
    true_peak_db: float
    loudness_lufs: float | None
    rms_db: float
    crest_db: float
    noise_floor_db: float
    dc_offset: float
    clipped_runs: int
    silent_fraction: float
    dual_mono: bool
    correlation: float | None

    def to_dict(self) -> dict:
        return asdict(self)


def frame_rms_db(audio: np.ndarray, rate: int, frame_s: float = 0.05) -> np.ndarray:
    parallel.check()
    size = max(1, int(frame_s * rate))
    count = max(1, audio.shape[0] // size)
    frames = audio[: count * size].reshape(count, -1)
    return 10 * np.log10(np.maximum((frames**2).mean(axis=1), 1e-12))


def active_mask(audio: np.ndarray, rate: int, frame_s: float = 0.05, below_loud_db: float = 30.0) -> np.ndarray:
    """Frames where the track is really playing, not resting."""
    rms = frame_rms_db(audio, rate, frame_s)
    return rms > max(-70.0, np.percentile(rms, 95) - below_loud_db)


def dynamic_spread_db(audio: np.ndarray, rate: int) -> float:
    """How far loud playing sits above typical playing, ignoring rests."""
    rms = frame_rms_db(audio, rate)[active_mask(audio, rate)]
    return float(np.percentile(rms, 95) - np.percentile(rms, 50)) if rms.size else 0.0


def count_clipped_runs(audio: np.ndarray) -> int:
    """Flat tops: three or more identical full-level samples in a row at the file's peak."""
    peak = np.abs(audio).max(initial=0.0)
    if peak < 0.5:
        return 0
    runs = 0
    for channel in audio.T:
        flat = (np.abs(channel) >= peak * 0.9999).astype(np.int8)
        edges = np.diff(np.concatenate([[0], flat, [0]]))
        runs += int(((np.flatnonzero(edges == -1) - np.flatnonzero(edges == 1)) >= 3).sum())
    return runs


def analyse(audio: np.ndarray, rate: int) -> TrackAnalysis:
    peak = levels.sample_peak_db(audio)
    rms = frame_rms_db(audio, rate)
    active = active_mask(audio, rate)
    rms_db = float(10 * np.log10(np.mean(10 ** (rms[active] / 10)))) if active.any() else levels.SILENCE_DB
    correlation, dual_mono = None, False
    if audio.shape[1] == 2:
        left, right = audio.T
        dual_mono = bool(np.abs(left - right).max() <= 1e-4 * max(np.abs(audio).max(), 1e-9))
        energy = np.sqrt((left @ left) * (right @ right))
        correlation = float(left @ right / energy) if energy > 0 else None
    return TrackAnalysis(
        sample_peak_db=peak,
        true_peak_db=levels.true_peak_db(audio),
        loudness_lufs=levels.integrated_loudness(audio, rate),
        rms_db=rms_db,
        crest_db=peak - rms_db,
        noise_floor_db=float(np.percentile(rms, 5)),
        dc_offset=float(np.abs(audio.mean(axis=0)).max()),
        clipped_runs=count_clipped_runs(audio),
        silent_fraction=float((~active).mean()),
        dual_mono=dual_mono,
        correlation=correlation,
    )


def track_warnings(name: str, a: TrackAnalysis, subtype: str) -> list[str]:
    if a.loudness_lufs is None:
        return [f"{name}: this track is silent or shorter than half a second, so it was left out of the decisions."]
    out = []
    if a.clipped_runs:
        out.append(f"{name}: the recording looks clipped in {a.clipped_runs} place(s). Mixing cannot undo that; "
                   "re-record with a lower input level if you can hear distortion.")
    if a.loudness_lufs < -40:
        out.append(f"{name}: recorded very quietly ({a.loudness_lufs:.0f} LUFS). Raising it also raises its noise.")
    if a.dc_offset > 0.005:
        out.append(f"{name}: has a DC offset. The high-pass filter removes it.")
    if a.correlation is not None and a.correlation < -0.2:
        out.append(f"{name}: left and right are largely out of phase and will partly cancel in mono.")
    if subtype.startswith(("MPEG", "VORBIS", "OPUS")):
        out.append(f"{name}: this is a lossy file. Use the original WAV if you have it.")
    return out


def noise_warnings(tracks: list[tuple[str, TrackAnalysis]]) -> list[str]:
    """One line for all noisy tracks: in a live recording nearly every mic is one."""
    noisy = [(name, a.rms_db - a.noise_floor_db) for name, a in tracks if a.loudness_lufs is not None
             and a.silent_fraction > 0.05 and a.rms_db - a.noise_floor_db < 35 and a.noise_floor_db > -75]
    if not noisy:
        return []
    low, high = (round(f(x for _, x in noisy)) for f in (min, max))
    return [f"The gaps in the playing are not silent in {', '.join(name for name, _ in noisy)}: what is left is only "
            f"{f'{low} to {high}' if low != high else low} dB quieter. It can be hum, hiss, or other instruments reaching the microphone."]


def third_octave_db(audio: np.ndarray, rate: int) -> np.ndarray:
    """Long-term level in each third-octave band, taken from the parts that are playing."""
    parallel.check()
    mask = np.repeat(active_mask(audio, rate), max(1, int(0.05 * rate)))
    playing = audio[: mask.size][mask[: audio.shape[0]]]
    if playing.shape[0] < 4096:
        playing = audio
    freqs, power = welch(playing, rate, nperseg=min(16384, playing.shape[0]), axis=0)
    power = power.sum(axis=1)
    edge = 2 ** (1 / 6)
    out = np.full(THIRD_OCTAVES.size, levels.SILENCE_DB)
    for i, centre in enumerate(THIRD_OCTAVES):
        band = (freqs >= centre / edge) & (freqs < centre * edge)
        if band.any():
            out[i] = 10 * np.log10(max(power[band].sum() * freqs[1], 1e-12))
    return out


def band_excess(spectrum: np.ndarray, low: float, high: float) -> tuple[float, float]:
    """How far a region stands above the octaves on both sides of it, and where it peaks.

    The track is only ever compared with itself, not with an "ideal" tone. Taking the louder
    neighbour matters: a guitar speaker rolls off steeply above about 5 kHz, and a lead part has
    little below 200 Hz, and neither of those should make the region beside it look like a problem.
    """
    def level(mask: np.ndarray) -> float:
        return float(10 * np.log10(np.mean(10 ** (spectrum[mask] / 10)))) if mask.any() else levels.SILENCE_DB

    f = THIRD_OCTAVES
    region = (f >= low) & (f <= high)
    beside = max(level((f >= low / 2) & (f < low)), level((f > high) & (f <= high * 2)))
    return level(region) - beside, float(f[region][np.argmax(spectrum[region])])


def lowest_note_hz(spectrum: np.ndarray, floor_hz: float) -> float:
    """Lowest third-octave band that carries real playing, ignoring anything below `floor_hz`.

    The floor keeps rumble, mains hum and DC offset from being mistaken for low notes.
    """
    strong = (THIRD_OCTAVES >= floor_hz) & (spectrum > spectrum.max() - 25)
    return float(THIRD_OCTAVES[np.argmax(strong)]) if strong.any() else floor_hz
