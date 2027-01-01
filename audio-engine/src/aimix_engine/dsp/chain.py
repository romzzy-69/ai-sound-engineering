"""Runs a validated list of operations."""

from __future__ import annotations

import numpy as np

from .. import parallel
from .. import plan as p
from . import filters
from . import dynamics


def db_gain(db: float) -> float:
    return 10 ** (db / 20)


def compressor_settings(op: p.Compressor) -> dict:
    return op.model_dump(include={"threshold_db", "ratio", "knee_db", "attack_ms", "release_ms", "sidechain_hpf_hz"})


def follow(audio: np.ndarray, rate: int, op):
    """For an operation that reacts to the sound: what it decides from `audio`, ready to apply to any mic. Else None."""
    match op:
        case p.Compressor():
            gain = dynamics.compressor_gain_db(audio, rate, **compressor_settings(op)) + op.makeup_db
        case p.Gaps():
            gain = dynamics.gaps_gain_db(audio.shape[0], rate, op.playing_s, op.reduce_db)
        case p.Ride():
            gain = dynamics.ride_gain_db(audio, rate, level_db=op.level_db, floor_db=op.floor_db, amount=op.amount, range_db=op.range_db)
        case p.DeEsser():
            sos, top = dynamics.de_esser(audio, rate, freq_hz=op.freq_hz, threshold_db=op.threshold_db, max_db=op.max_db)
            return lambda x: x + filters.apply(x, sos) * (top - 1)[:, None]
        case _:
            return None
    linear = (10 ** (gain / 20))[:, None]
    return lambda x: x * linear


def run_operation(audio: np.ndarray, rate: int, op) -> np.ndarray:
    parallel.check()
    match op:
        case p.HighPass():
            return filters.apply(audio, filters.high_pass(rate, op.freq_hz, op.slope_db_per_octave))
        case p.LowPass():
            return filters.apply(audio, filters.low_pass(rate, min(op.freq_hz, rate * 0.49), op.slope_db_per_octave))
        case p.Bell():
            return filters.apply(audio, filters.bell(rate, min(op.freq_hz, rate * 0.45), op.gain_db, op.q))
        case p.Shelf():
            return filters.apply(audio, filters.shelf(rate, op.freq_hz, op.gain_db, high=op.op == "high_shelf"))
    if change := follow(audio, rate, op):
        return change(audio)
    raise ValueError(f"Unsupported operation: {op!r}")


def run(audio: np.ndarray, rate: int, operations) -> np.ndarray:
    for op in operations:
        audio = run_operation(audio, rate, op)
    return audio


def run_together(mics: list[np.ndarray], rate: int, operations) -> list[np.ndarray]:
    """Process several mics on one instrument as a unit.

    Filters are identical for each mic, and anything that reacts to the sound follows their sum and does the same to all.
    So the mics keep their phase relationship, and the separate exports still add up.
    """
    for op in operations:
        change = follow(np.sum(mics, axis=0), rate, op) if len(mics) > 1 else None
        mics = [change(m) if change else run_operation(m, rate, op) for m in mics]
    return mics
