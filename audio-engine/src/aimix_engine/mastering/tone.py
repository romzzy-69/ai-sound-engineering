"""Overall tone: how far a mix is from finished records, and a few broad filters that take it part of the way."""

from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import lsq_linear
from scipy.signal import sosfreqz

from .. import plan as p
from ..analysis import THIRD_OCTAVES, third_octave_db
from ..dsp import filters

# Pestana et al., "Spectral characteristics of popular commercial recordings 1950-2010" (AES 135, paper 8960): about 5 dB less
# per octave from 100 Hz to 4 kHz, gradually steeper above, and a strong roll-off below about 60 Hz. That is for bands
# of equal width in Hz. Third octaves get wider as they go up, which makes it 2 dB here. The bend above 4 kHz is a reading of "gradually".
_KNOWN = {31: -6, 40: -1, 50: 3, 63: 5, 100: 5.3, 4000: -5.3, 6300: -7.3, 8000: -8.6, 10000: -10.2, 12500: -12.2, 16000: -15}
RECORDS_DB = np.interp(np.log2(THIRD_OCTAVES), np.log2(list(_KNOWN)), list(_KNOWN.values()))
TOLERANCE_DB = 2.0  # records differ from each other by more than this, so small differences are character
SHARE = 0.6  # of what is left after the tolerance
_MIDDLE = (THIRD_OCTAVES >= 200) & (THIRD_OCTAVES <= 2000)
_JUDGED = THIRD_OCTAVES >= 45


def against_records_db(audio: np.ndarray, rate: int, darker_db: float = 0) -> np.ndarray:
    """Above zero where the mix has more than finished records usually do. `darker_db` is how much softer the style's top end is."""
    usual = RECORDS_DB - darker_db * np.clip(np.log2(THIRD_OCTAVES / 1000) / 3, 0, 1)
    spectrum = third_octave_db(audio, rate)
    difference = gaussian_filter1d(spectrum - usual, 1.2, mode="nearest")  # single notes are not tone
    return difference - difference[_MIDDLE].mean()


def balance_tone(audio: np.ndarray, rate: int, *, darker_db: float, most_db: float, lows: bool) -> list[p.Bell | p.Shelf]:
    """`lows` says whether anything in the song is meant to reach down there. Otherwise a boost would only raise rumble."""
    off = against_records_db(audio, rate, darker_db)
    wanted = -SHARE * np.sign(off) * np.maximum(np.abs(off) - TOLERANCE_DB, 0)
    if np.abs(wanted[_JUDGED]).max() < 0.4:
        return []
    shapes = [  # operation, and the most it may cut or boost
        (p.Shelf(op="low_shelf", freq_hz=95, gain_db=1, reason=""), -most_db, most_db if lows else 0.0),
        (p.Bell(freq_hz=300, gain_db=1, q=0.6, reason=""), -most_db, 0.4 * most_db),
        (p.Bell(freq_hz=2800, gain_db=1, q=0.5, reason=""), -0.8 * most_db, 0.7 * most_db),
        (p.Shelf(op="high_shelf", freq_hz=7000, gain_db=1, reason=""), -most_db, most_db)]
    freqs = np.minimum(THIRD_OCTAVES, rate * 0.45)
    effects = []
    for op, _, _ in shapes:
        sos = (filters.bell(rate, op.freq_hz, 1, op.q) if op.op == "bell" else filters.shelf(rate, op.freq_hz, 1, high=op.op == "high_shelf"))
        effects.append(20 * np.log10(np.abs(sosfreqz(sos, freqs, fs=rate)[1])))
    names = ("the lows", "the low mids", "the clarity range", "the top end")
    regions = ((45, 110), (180, 500), (1800, 4500), (6000, 16500))
    found = [float(off[(THIRD_OCTAVES >= low) & (THIRD_OCTAVES <= high)].mean()) for low, high in regions]
    # A filter may only work against what was found in its own range, never make up for another one.
    lowest = [low if there > 0 else 0.0 for (_, low, _), there in zip(shapes, found, strict=True)]
    highest = [high if there < 0 else 0.0 for (_, _, high), there in zip(shapes, found, strict=True)]
    fit = lsq_linear(np.column_stack(effects)[_JUDGED], wanted[_JUDGED], (np.array(lowest) - 1e-6, np.array(highest) + 1e-6))
    out = []
    for (op, _, _), gain, name, there in zip(shapes, fit.x, names, found, strict=True):
        gain = round(float(gain), 1)
        if abs(gain) < 0.4:
            continue
        out.append(op.model_copy(update={"gain_db": gain, "reason":
            f"Overall tone: {name} {'were' if name.endswith('s') else 'was'} {abs(there):.1f} dB "
            f"{'above' if there > 0 else 'below'} what finished records usually have. Moves part of the way."}))
    return out
