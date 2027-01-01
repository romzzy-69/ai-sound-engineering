"""Small, reusable engineering decisions shared by mixing and mastering."""

from __future__ import annotations

import numpy as np

from .. import parallel
from ..analysis import active_mask, band_excess, dynamic_spread_db, frame_rms_db, third_octave_db
from ..dsp.chain import compressor_settings
from ..dsp.dynamics import compressor_gain_db, ride_gain_db
from ..dsp import filters
from ..plan import Bell, Compressor, DeEsser, Ride


def tone_cut(audio, rate, *, low, high, tolerance_db, max_cut_db, problem) -> Bell | None:
    """A broad, gentle cut when a region sticks out from what surrounds it."""
    excess, freq = band_excess(third_octave_db(audio, rate), low, high)
    cut = min(max_cut_db, 0.6 * (excess - tolerance_db))
    if cut < 0.5:
        return None
    return Bell(freq_hz=round(freq), gain_db=-round(cut, 1), q=0.9,
                reason=f"{problem} around {freq:.0f} Hz stood {excess:.1f} dB above the range on either side.")


def compression_amount_db(audio, rate, op: Compressor) -> float:
    """Gain reduction on the louder moments (95th percentile while playing)."""
    gain = compressor_gain_db(audio, rate, **compressor_settings(op))
    mask = np.repeat(active_mask(audio, rate), max(1, int(0.05 * rate)))[: gain.size]
    playing = gain[: mask.size][mask]
    return float(-np.percentile(playing, 5)) if playing.size else 0.0


def fit_compressor(audio, rate, *, above_spread_db, max_db, ratio, attack_ms, release_ms, hpf=None) -> Compressor | None:
    """Compress only when playing is uneven, then set the threshold from measured gain reduction."""
    parallel.check()
    spread = dynamic_spread_db(audio, rate)
    if spread <= above_spread_db or max_db <= 0:
        return None
    wanted = min(max_db, 0.5 + 0.6 * (spread - above_spread_db))
    slope = 1 - 1 / ratio
    size = max(1, int(0.05 * rate))
    frames = np.abs(audio[: audio.shape[0] // size * size]).reshape(-1, size * audio.shape[1]).max(axis=1)
    threshold = 20 * np.log10(max(np.percentile(frames[active_mask(audio, rate)], 95), 1e-3)) - wanted / slope
    for _ in range(6):
        op = Compressor(
            threshold_db=round(float(np.clip(threshold, -60, 0)), 1), ratio=ratio, knee_db=6,
            attack_ms=attack_ms, release_ms=release_ms, sidechain_hpf_hz=hpf,
            reason=f"Loud moments were {spread:.1f} dB above typical playing. Evens them out by about {wanted:.1f} dB.")
        error = compression_amount_db(audio, rate, op) - wanted
        if abs(error) < 0.25:
            break
        threshold += error / slope
    return op


def fit_ride(audio, rate, *, amount: float, range_db: float) -> Ride | None:
    """Steer the phrases of a lead towards its typical level, by part of the difference."""
    rms, active = frame_rms_db(audio, rate), active_mask(audio, rate, below_loud_db=24)
    if active.sum() < 100 or amount <= 0 or range_db <= 0:
        return None
    level = float(10 * np.log10(np.mean(10 ** (rms[active] / 10))))
    op = Ride(level_db=round(float(np.clip(level, -80, 0)), 1), floor_db=round(float(np.clip(np.percentile(rms, 95) - 24, -120, 0)), 1),
              amount=amount, range_db=range_db, reason="Brings quiet phrases up and loud ones down, slowly, so the part stays in its place.")
    moves = ride_gain_db(audio, rate, level_db=op.level_db, floor_db=op.floor_db, amount=amount, range_db=range_db)
    low, high = np.percentile(moves[: active.size * max(1, int(0.05 * rate))][:: max(1, int(0.05 * rate))][: active.size][active], [2, 98])
    if high - low < 1:
        return None  # already even
    return op.model_copy(update={"reason": f"Brings quiet phrases up by as much as {max(high, 0):.1f} dB and loud ones down by "
                                           f"{max(-low, 0):.1f} dB, slowly, so the part keeps its place."})


def fit_de_esser(audio, rate, *, max_db: float) -> DeEsser | None:
    """Only for a voice whose sharpest "s" sounds rise above the body of its own words."""
    if max_db <= 0:
        return None
    active = active_mask(audio, rate)
    top = frame_rms_db(filters.apply(audio, filters.high_pass(rate, 5500, 12)), rate)
    body = frame_rms_db(filters.apply(audio, np.vstack([filters.high_pass(rate, 250, 12), filters.low_pass(rate, 4000, 12)])), rate)
    if active.sum() < 100:
        return None
    words = float(10 * np.log10(np.mean(10 ** (body[active] / 10))))
    sharp = float(np.percentile(top[active], 98)) - words
    if sharp < -11:
        return None
    wanted = min(max_db, 1.5 + 0.7 * (sharp + 11))
    return DeEsser(freq_hz=5500, threshold_db=round(float(np.clip(words + sharp + 6 - wanted / 0.8, -80, 0)), 1), max_db=round(wanted, 1),
                   reason=f'Softens sharp "s" sounds by up to {wanted:.0f} dB. Nothing else is touched.')


def tame_peaks(audio, rate, *, max_db: float, normal_db: float = 14.0) -> Compressor | None:
    """Catch stray hits that stand far above the playing, such as a knock or a slapped string.

    `normal_db` is how far peaks may sit above typical loud playing before they count as stray.
    """
    parallel.check()
    size = max(1, int(0.05 * rate))
    frames = np.abs(audio[: audio.shape[0] // size * size]).reshape(-1, size * audio.shape[1]).max(axis=1)
    active = active_mask(audio, rate)
    if max_db < 1 or not active.any():
        return None
    peak = 20 * np.log10(max(frames.max(), 1e-6))
    playing = np.percentile(frame_rms_db(audio, rate)[active], 90)
    excess = peak - playing - normal_db
    if excess < 1.5:
        return None
    wanted = min(excess, max_db)
    return Compressor(threshold_db=round(float(np.clip(peak - wanted / 0.75, -60, 0)), 1), ratio=4, knee_db=3, attack_ms=0.5,
                      release_ms=60, reason=f"The sharpest hits stood {peak - playing:.0f} dB above the playing. "
                                            f"Catches only those, by up to {wanted:.0f} dB.")
