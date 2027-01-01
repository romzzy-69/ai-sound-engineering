import numpy as np
import pyloudnorm
import pytest
from scipy.signal import resample_poly, sosfreqz
from synth import lead, rhythm

from aimix_engine import audio_io
from aimix_engine.dsp import dynamics, filters, levels, spatial

RATE = 48000


def tone(freq, seconds, db=0.0, rate=RATE, phase=0.0):
    t = np.arange(int(seconds * rate)) / rate
    return (10 ** (db / 20) * np.sin(2 * np.pi * freq * t + phase))[:, None]


def response_db(sos, *freqs):
    return 20 * np.log10(np.abs(sosfreqz(sos, worN=np.array(freqs, float), fs=RATE)[1]))


def test_bell_hits_its_gain_and_leaves_the_rest():
    centre, far = response_db(filters.bell(RATE, 1000, -4, 1), 1000, 30)
    assert centre == pytest.approx(-4, abs=1e-6) and far == pytest.approx(0, abs=0.05)


@pytest.mark.parametrize("high", [True, False])
@pytest.mark.parametrize("gain", [5.0, -5.0])
def test_shelves_lift_only_their_side(high, gain):
    low_end, corner, high_end = response_db(filters.shelf(RATE, 1000, gain, high), 20, 1000, 20000)
    assert corner == pytest.approx(gain / 2, abs=0.01)
    assert (high_end, low_end) == pytest.approx((gain, 0) if high else (0, gain), abs=0.1)


@pytest.mark.parametrize("slope", [12, 24])
def test_high_pass_slope(slope):
    corner, octave, two = response_db(filters.high_pass(RATE, 200, slope), 200, 50, 25)
    assert corner == pytest.approx(-3.01, abs=0.01) and octave - two == pytest.approx(slope, abs=0.2)


def test_compressor_follows_its_ratio():
    gain = dynamics.compressor_gain_db(tone(1000, 1, -8), RATE, threshold_db=-20, ratio=4, knee_db=0, attack_ms=0.5,
                                       release_ms=1000)
    assert gain[RATE // 2 :].mean() == pytest.approx(-9, abs=0.3)
    quiet = dynamics.compressor_gain_db(tone(1000, 1, -30), RATE, threshold_db=-20, ratio=4, knee_db=6, attack_ms=5,
                                        release_ms=100)
    assert not quiet.any()


@pytest.mark.parametrize("rate", [44100, 48000, 96000])
def test_limiter_holds_true_peaks(rate):
    rng = np.random.default_rng(0)
    audio = rng.normal(0, 0.1, (rate * 3, 2))
    audio[rate : rate + 400] *= 30
    out = dynamics.limit(audio, rate, -1.05, 100)
    independent = 20 * np.log10(np.abs(resample_poly(out, 16, 1, axis=0)).max())
    assert independent <= -0.95
    assert out.shape == audio.shape


def test_limiter_leaves_quiet_audio_alone():
    audio = tone(440, 1, -12)
    np.testing.assert_allclose(dynamics.limit(audio, RATE, -1, 100), audio, atol=1e-12)


def test_true_peak_finds_peaks_between_samples():
    audio = tone(RATE / 4, 1, phase=np.pi / 4)
    assert levels.sample_peak_db(audio) == pytest.approx(-3.01, abs=0.01)
    assert levels.true_peak_db(audio[2000:-2000]) == pytest.approx(0, abs=0.35)  # includes the abrupt edges


def test_true_peak_does_not_depend_on_chunks():
    audio = rhythm(3)
    np.testing.assert_allclose(levels.true_peak_envelope(audio, chunk=5000), levels.true_peak_envelope(audio), atol=1e-9)


def test_loudness_reference_tone():
    assert levels.integrated_loudness(tone(997, 5), RATE) == pytest.approx(-3.01, abs=0.05)


@pytest.mark.parametrize("rate", [44100, 48000, 96000])
def test_loudness_agrees_with_independent_meter(rate):
    for audio in (rhythm(8, rate), lead(8, rate, start_s=4.0), np.hstack([rhythm(8, rate), lead(8, rate)])):
        theirs = pyloudnorm.Meter(rate).integrated_loudness(audio)
        assert levels.integrated_loudness(audio, rate) == pytest.approx(theirs, abs=0.1)


def test_loudness_range_reference():  # EBU Tech 3342 case 1: -20 then -30 LUFS gives 10 LU
    audio = np.repeat(np.concatenate([tone(1000, 20, -20), tone(1000, 20, -30)]), 2, axis=1)
    assert levels.loudness_range(audio, RATE) == pytest.approx(10, abs=1)


def test_silence_has_no_loudness():
    assert levels.integrated_loudness(np.zeros((RATE, 2)), RATE) is None
    assert levels.integrated_loudness(np.ones((100, 1)), RATE) is None


def test_pan_keeps_power_and_stereo_passes_through():
    for pan in (-1, -0.35, 0, 0.8):
        assert (spatial.place(spatial.to_stereo(np.ones((4, 1))), pan) ** 2).sum(axis=1) == pytest.approx(1)
    stereo = np.hstack([rhythm(1), lead(1, start_s=0)])
    np.testing.assert_allclose(spatial.place(stereo, 0), stereo, atol=1e-12)


@pytest.mark.parametrize("rates", [(44100, 48000), (96000, 44100), (48000, 96000)])
def test_resampling_keeps_time(rates):
    audio = np.zeros((rates[0], 1))
    audio[rates[0] // 2] = 1
    out = audio_io.resample(audio, *rates)
    assert abs(int(np.abs(out).argmax()) - rates[1] // 2) <= 1 and abs(out.shape[0] - rates[1]) <= 1
