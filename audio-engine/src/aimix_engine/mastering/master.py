"""Mastering, applied only to the finished stereo mix."""

from __future__ import annotations

import numpy as np

from .. import plan as p
from ..brief import MasterAdjust
from ..dsp import chain, dynamics, levels
from ..dsp.chain import db_gain
from ..mixing.decisions import fit_compressor, tame_peaks
from ..profiles import DeliveryProfile
from .tone import balance_tone

SAFETY_DB = 0.05  # the limiter aims slightly under the ceiling


def render_master(mix: np.ndarray, plan: p.MasterPlan, rate: int) -> np.ndarray:
    audio = chain.run(mix, rate, plan.operations) * db_gain(plan.gain_db)
    return dynamics.limit(audio, rate, plan.ceiling_dbtp - SAFETY_DB, plan.limiter_release_ms)


def plan_master(mix: np.ndarray, rate: int, delivery: DeliveryProfile,
                adjust: MasterAdjust = MasterAdjust(), *, darker_db: float = 0, lows: bool = True) -> tuple[p.MasterPlan, list[str]]:
    target = float(np.clip(delivery.target_lufs + adjust.loudness_db, -30, -6))
    # Asking for a louder master also accepts more limiting, and asking for more life accepts less.
    allowance = max(0.5, delivery.max_limiting_db + max(0.0, adjust.loudness_db) + 1.5 * adjust.control)
    notes: list[str] = []
    ops: list = []
    ops += balance_tone(mix, rate, darker_db=darker_db, most_db=delivery.max_tone_db, lows=lows)
    if adjust.warmth_db:
        ops.append(p.Bell(freq_hz=180, gain_db=adjust.warmth_db, q=0.5, reason="You asked for a change in overall warmth."))
    if adjust.brightness_db:
        ops.append(p.Shelf(op="high_shelf", freq_hz=7000, gain_db=adjust.brightness_db,
                           reason="You asked for a change in overall brightness."))
    # Two gentle stages sound cleaner than one that works hard: the sharpest hits first, then the limiter for the rest.
    shaped = chain.run(mix, rate, ops)
    peaks = tame_peaks(shaped, rate, max_db=max(0.0, delivery.max_peak_db * (1 + min(adjust.control, 0))), normal_db=10)
    if peaks:
        ops.append(peaks)
        shaped = chain.run(shaped, rate, [peaks])
    glue = fit_compressor(shaped, rate, above_spread_db=delivery.glue_above_spread_db,
                          max_db=delivery.max_glue_db * (1 + adjust.control), ratio=1.5, attack_ms=30, release_ms=200, hpf=100)
    if glue:
        ops.append(glue)
        shaped = chain.run(shaped, rate, [glue])
    if not ops:
        notes.append("The mix needed no EQ or compression at the mastering stage.")

    audio = shaped
    envelope = levels.true_peak_envelope(audio)
    weighted = levels.channel_power(levels.k_weight(audio, rate))
    ceiling = db_gain(delivery.ceiling_dbtp - SAFETY_DB)

    def attempt(gain_db: float, step: int = 1) -> tuple[float, float]:
        """Loudness and limiting at a given gain. A step above 1 gives a quick, close estimate."""
        size = envelope.size // step * step
        peaks = envelope[:size].reshape(-1, step).max(axis=1) if step > 1 else envelope
        power = weighted[:size].reshape(-1, step).mean(axis=1) if step > 1 else weighted
        gain = dynamics.limiter_gain(peaks * db_gain(gain_db), rate / step, ceiling, delivery.limiter_release_ms)
        # The limiter's gain moves slowly, so it can be applied after the K-weighting filter.
        loudness = levels.weighted_power_loudness(power * (gain * db_gain(gain_db)) ** 2, rate / step)
        return (-70.0 if loudness is None else loudness), float(-20 * np.log10(np.percentile(gain, 0.1)))

    # Find the most gain that respects both the loudness target and the limiting allowance.
    low, high = -30.0, 40.0
    for _ in range(14):
        middle = (low + high) / 2
        loudness, limiting = attempt(middle, step=16)
        if loudness > target or limiting > allowance:
            high = middle
        else:
            low = middle
    gain_db = round(low, 2)
    # Confirm at full resolution, backing off if the estimate was slightly generous.
    for _ in range(4):
        loudness, limiting = attempt(gain_db)
        over = max(loudness - target, limiting - allowance)
        if over <= 0.02:
            break
        gain_db = round(gain_db - over - 0.01, 2)
    if loudness < target - 0.3:
        reason = (f"Stopped at {loudness:.1f} LUFS instead of {target:.0f}, because going louder needs more "
                  f"than {allowance:.1f} dB of limiting and would blunt the attack of the notes.")
    else:
        reason = f"Reached {loudness:.1f} LUFS with up to {max(limiting, 0.0) + 0.0:.1f} dB of limiting."
    notes.append(reason)

    plan = p.MasterPlan(operations=ops, gain_db=gain_db, ceiling_dbtp=delivery.ceiling_dbtp,
                        limiter_release_ms=delivery.limiter_release_ms, target_lufs=target, reason=reason)
    over = levels.true_peak_db(render_master(mix, plan, rate)) - delivery.ceiling_dbtp
    if over > 0:
        plan = plan.model_copy(update={"ceiling_dbtp": round(plan.ceiling_dbtp - over - 0.01, 2)})
    return plan, notes
