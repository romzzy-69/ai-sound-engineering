"""Checks that the engineering decisions do what they say, on signals with a known problem."""

import numpy as np
import pytest
from helpers import RATE, plan_in_memory
from scipy.signal import butter, sosfilt
from synth import lead, rhythm

from aimix_engine import mics
from aimix_engine.analysis import band_excess, third_octave_db
from aimix_engine.dsp import filters, levels
from aimix_engine.mixing import planner, render
from aimix_engine.profiles import load_style

ROCK = load_style("rock")


def solo_operations(audio, role="rhythm_guitar"):
    return plan_in_memory(("X", role, [("close", audio)], {}))[0].parts[0].operations


def duo(r=None, l=None, r_adjust=None, l_adjust=None, **choices):
    return plan_in_memory(("R", "rhythm_guitar", [("close", rhythm() if r is None else r)], r_adjust or {}),
                          ("L", "lead_guitar", [("close", lead() if l is None else l)], l_adjust or {}), **choices)


def pink(seconds=6):
    """Equal energy in every octave, so the only tone problem is the one a test adds."""
    spectrum = np.fft.rfft(np.random.default_rng(0).normal(size=seconds * RATE))
    audio = np.fft.irfft(spectrum / np.sqrt(np.maximum(np.arange(spectrum.size), 1)))
    return (audio / np.abs(audio).max() * 0.3)[:, None]


def test_rumble_and_dc_do_not_lower_the_high_pass():
    t = np.arange(rhythm().shape[0]) / RATE
    dirty = rhythm() + 0.02 + 0.1 * np.sin(2 * np.pi * 20 * t)[:, None]
    assert solo_operations(dirty)[0].freq_hz == solo_operations(rhythm())[0].freq_hz
    assert 40 <= solo_operations(rhythm())[0].freq_hz <= 70


@pytest.mark.parametrize("freq,region,problem", [(280, (180, 450), "Muddiness"), (3700, (2500, 5500), "Harshness")])
def test_a_real_tone_problem_is_found_and_reduced(freq, region, problem):
    def tone_cuts(audio):
        return [op for op in solo_operations(audio) if op.op == "bell"]

    def excess(audio):
        return band_excess(third_octave_db(audio, RATE), *region)[0]

    assert not tone_cuts(pink())
    bad = filters.apply(pink(), filters.bell(RATE, freq, 9, 1.4))
    (cut,) = tone_cuts(bad)
    assert problem in cut.reason and region[0] <= cut.freq_hz <= region[1] and -3 <= cut.gain_db <= -0.5
    fixed = filters.apply(bad, filters.bell(RATE, cut.freq_hz, cut.gain_db, cut.q))
    assert excess(bad) - excess(fixed) >= 0.4 * -cut.gain_db


def test_low_notes_of_a_melody_are_not_called_mud():
    bad = filters.apply(pink(), filters.bell(RATE, 280, 9, 1.4))
    assert not [op for op in solo_operations(bad, "saxophone") if op.op == "bell"]


@pytest.mark.parametrize("make", [rhythm, lead])
def test_ordinary_tone_is_left_alone(make):
    """A normal speaker roll-off, or a part with no low notes, is not a tone problem."""
    assert not [op for op in solo_operations(make()) if op.op == "bell"]


def test_space_made_for_the_focus_is_kept():
    plan, _, out = duo()
    rhythm_plan = plan.parts[0]
    cut = [op for op in rhythm_plan.operations if "room for" in op.reason]
    assert cut, "this pair is known to compete"
    without = plan.model_copy(update={"parts": [rhythm_plan.model_copy(update={
        "operations": [o for o in rhythm_plan.operations if o not in cut]}), plan.parts[1]]})
    plain = render.render_mix(without, [rhythm(), lead()])
    target = levels.integrated_loudness(out.tracks[1], RATE) - ROCK.focus_lu
    plain_rhythm = plain.tracks[0] * 10 ** ((target - levels.integrated_loudness(plain.tracks[0], RATE)) / 20)
    gained = planner.presence_gap_db(out.tracks[1], out.tracks[0], RATE) - planner.presence_gap_db(
        plain.tracks[1], plain_rhythm, RATE)
    assert gained >= 0.45 * -cut[0].gain_db


def test_upper_mids_are_never_hollowed_out():
    plan, _, _ = duo(r=filters.apply(rhythm(), filters.bell(RATE, 3500, 12, 1.4)))
    assert sum(op.gain_db for op in plan.parts[0].operations if op.op == "bell" and op.freq_hz >= 2000) >= -4.01


def test_two_mono_parts_stay_even_left_to_right():
    left, right = (duo()[2].mix ** 2).mean(axis=0)
    assert abs(10 * np.log10(left / right)) <= 2.1


def test_doubled_rhythm_goes_wide_and_lead_stays_central():
    plan, notes, _ = plan_in_memory(
        ("R1", "rhythm_guitar", [("close", rhythm(seed=1))], {}), ("R2", "rhythm_guitar", [("close", rhythm(seed=5))], {}),
        ("L", "lead_guitar", [("close", lead())], {}))
    a, b, c = (x.pan for x in plan.parts)
    assert a == -b and abs(a) >= 0.6 and c == 0
    assert not any("one mono rhythm" in w for w in notes.warnings)


def test_stray_hits_are_caught_and_ordinary_playing_is_not():
    hits = rhythm() * 0.1
    hits[RATE * 3 : RATE * 3 + 200] += 0.9 * np.hanning(200)[:, None]
    assert any("sharpest hits" in op.reason for op in solo_operations(hits))
    assert not any("sharpest hits" in op.reason for op in solo_operations(rhythm()))


def test_requests_do_what_they_say():
    def measured(**options):
        _, _, out = duo(**options)
        r, l = (levels.integrated_loudness(t, RATE) for t in out.tracks)
        wet = None if out.reverb_return is None else levels.integrated_loudness(out.reverb_return, RATE)
        return l - r, wet, levels.integrated_loudness(sum(out.tracks), RATE), out

    normal, wet, dry, plain = measured()
    assert dry - wet == pytest.approx(ROCK.reverb_below_mix_lu, abs=0.1)
    assert measured(l_adjust={"level_db": 2})[0] - normal == pytest.approx(2, abs=0.05)
    _, wet, dry, _ = measured(reverb_db=4)
    assert dry - wet == pytest.approx(ROCK.reverb_below_mix_lu - 4, abs=0.1)
    assert measured(dry=True)[1] is None
    left, right = (measured(l_adjust={"pan": -1})[3].tracks[1] ** 2).sum(axis=0)
    assert left > 0 and right < left * 1e-9

    def balance(audio, split=3000):
        high = filters.apply(audio, filters.high_pass(RATE, split, 24))
        return levels.integrated_loudness(high, RATE) - levels.integrated_loudness(audio, RATE)

    bright = measured(l_adjust={"brightness_db": 4})[3]
    assert balance(bright.tracks[1], 8000) > balance(plain.tracks[1], 8000) + 1.5


# --- several mics on one instrument


def second_mic(audio, delay, gain=0.7, noise=0.003, seed=0):
    late = np.vstack([np.zeros((delay, 1)), audio[:-delay]]) if delay else audio
    return late * gain + np.random.default_rng(seed).normal(0, noise, audio.shape)


def sustained():
    """Long steady notes, like a wind instrument: the case that fools plain correlation."""
    t = np.arange(8 * RATE) / RATE
    notes = np.repeat([233.1, 261.6, 311.1, 349.2], 2 * RATE)
    phase = 2 * np.pi * np.cumsum(notes) / RATE
    breath = sosfilt(butter(2, (300, 5000), "bandpass", fs=RATE, output="sos"), np.random.default_rng(3).normal(0, 0.05, t.size))
    return ((sum(np.sin(k * phase) / k for k in range(1, 8)) + breath) * 0.2)[:, None]


@pytest.mark.parametrize("make", [rhythm, sustained])
@pytest.mark.parametrize("delay", [16, 95])
def test_mics_on_one_instrument_are_recognised(make, delay):
    found = mics.relate(make(), second_mic(make(), delay), RATE)
    assert found.same_performance and found.delay_ms == pytest.approx(delay / RATE * 1000, abs=0.05)


def test_different_parts_are_not_linked():
    assert not mics.relate(rhythm(), lead(), RATE).same_performance
    assert not mics.relate(rhythm(seed=1), rhythm(seed=5), RATE).same_performance  # a doubled take
    assert not mics.relate(rhythm(), np.zeros_like(rhythm()), RATE).same_performance


def test_one_mic_leads_and_the_others_support():
    audio = rhythm()
    plan, notes, _ = plan_in_memory(("G", "acoustic_guitar", [
        ("far", second_mic(audio, 95)), ("close", audio), ("di", second_mic(audio, 5, 0.3))], {}), style="jazz")
    loudness = [levels.integrated_loudness(a, RATE) for a in (second_mic(audio, 95), audio, second_mic(audio, 5, 0.3))]
    far, close, di = (level + mic.gain_db for level, mic in zip(loudness, plan.parts[0].mics, strict=True))
    assert close == pytest.approx(-20, abs=0.05) and far <= close - 6.9 and di <= close - 13.9
    assert plan.parts[0].mics[0].operations[0].op == "high_pass" and not plan.parts[0].mics[1].operations


def test_a_cancelling_mic_is_lowered_and_reported_but_never_flipped():
    audio = rhythm()
    plan, notes, _ = plan_in_memory(("G", "acoustic_guitar", [("close", audio), ("close", -audio)], {}))
    assert plan.parts[0].mics[1].gain_db < ROCK.second_mic_db and not any(m.flip_polarity for m in plan.mics)
    assert any("inverted polarity" in w for w in notes.warnings)
    fine, notes, _ = plan_in_memory(("G", "acoustic_guitar", [("close", audio), ("close", audio * 0.9)], {}))
    assert not notes.warnings


def test_mics_are_processed_as_one_so_their_sum_is_unchanged():
    """Exported mics must add up to exactly what processing their sum would give."""
    seconds = np.arange(rhythm().shape[0]) / RATE
    audio = rhythm() * np.where(seconds % 4 > 3, 1.0, 0.15)[:, None]  # mostly quiet, with loud bars
    plan, _, out = plan_in_memory(("G", "acoustic_guitar", [("close", audio), ("far", second_mic(audio, 95))], {}))
    part = plan.parts[0]
    assert any(op.op == "compressor" for op in part.operations)
    length = out.mix.shape[0]
    together = sum(render.render_mic(s, m, RATE, length) for s, m in zip((audio, second_mic(audio, 95)), part.mics))
    (expected,) = render.render_part([together], part, RATE)
    np.testing.assert_allclose(sum(out.tracks), expected * 10 ** (plan.session_trim_db / 20), atol=1e-9)


def test_low_and_lead_instruments_stay_in_the_middle():
    plan, _, _ = plan_in_memory(*((name, role, [("close", rhythm(seed=i))], {}) for i, (name, role) in enumerate([
        ("Bass", "bass"), ("Kick", "kick"), ("Banjo", "banjo"), ("Mandolin", "mandolin"), ("Vocals", "vocals")], 1)))
    pans = {x.name: x.pan for x in plan.parts}
    assert pans["Bass"] == pans["Kick"] == pans["Vocals"] == 0 and pans["Banjo"] < 0 < pans["Mandolin"]


def test_left_and_right_go_where_their_names_say():
    plan, notes, _ = plan_in_memory(("Overheads R", "cymbals", [("close", rhythm())], {}),
                                    ("Overheads L", "cymbals", [("close", rhythm() * 0.9)], {}))
    assert plan.parts[1].pan < 0 < plan.parts[0].pan and not any("same performance" in w for w in notes.warnings)


def test_leaking_mics_are_explained_without_moving_anything():
    a, b = rhythm(), lead()
    plan, notes, _ = plan_in_memory(("Banjo", "banjo", [("close", a + 0.7 * b)], {}),
                                    ("Mandolin", "mandolin", [("close", b + 0.7 * a)], {}))
    assert any("hear each other" in w for w in notes.warnings) and plan.parts[0].pan < 0 < plan.parts[1].pan


def test_same_performance_in_two_parts_is_not_split():
    plan, notes, _ = plan_in_memory(("A", "rhythm_guitar", [("close", rhythm())], {}),
                                    ("B", "rhythm_guitar", [("close", rhythm() * 0.5)], {}))
    assert all(x.pan == 0 for x in plan.parts) and any("same performance" in w for w in notes.warnings)
