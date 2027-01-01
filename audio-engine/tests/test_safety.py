import json
from typing import get_args

import numpy as np
import pytest
import soundfile as sf
from pydantic import ValidationError

from aimix_engine import audio_io, plan, profiles, session
from aimix_engine.analysis import analyse, noise_warnings, track_warnings


def test_never_overwrites(tmp_path):
    f = tmp_path / "a.wav"
    audio_io.write_wav(f, np.zeros((10, 2)), 48000)
    before = f.read_bytes()
    with pytest.raises(FileExistsError):
        audio_io.write_wav(f, np.ones((10, 2)) * 0.1, 48000)
    assert f.read_bytes() == before and list(tmp_path.iterdir()) == [f]


def test_refuses_to_clip_or_write_nan(tmp_path):
    for bad in (1.2, np.nan):
        with pytest.raises(ValueError):
            audio_io.write_wav(tmp_path / "a.wav", np.full((10, 1), bad), 48000)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("subtype,tolerance", [("PCM_16", 2.1 / 32768), ("PCM_24", 1 / 2**23), ("FLOAT", 1e-7)])
def test_formats_round_trip(tmp_path, subtype, tolerance):
    audio = np.random.default_rng(0).uniform(-0.9, 0.9, (5000, 2))
    audio_io.write_wav(tmp_path / "a.wav", audio, 44100, subtype)
    back, info = audio_io.load_audio(tmp_path / "a.wav")
    assert info.subtype == subtype and np.abs(back - audio).max() <= tolerance


def test_bad_files_are_explained(tmp_path):
    (tmp_path / "junk.wav").write_bytes(b"RIFF not really audio")
    sf.write(tmp_path / "six.wav", np.zeros((10, 6)), 48000)
    sf.write(tmp_path / "empty.wav", np.zeros((0, 1)), 48000)
    for name in ("junk.wav", "six.wav", "empty.wav", "missing.wav"):
        with pytest.raises(audio_io.AudioFileError, match=name):
            audio_io.load_audio(tmp_path / name)


@pytest.mark.parametrize("op", [
    {"op": "run_code", "code": "1"},
    {"op": "bell", "freq_hz": 1000, "gain_db": 20, "q": 1, "reason": ""},
    {"op": "bell", "freq_hz": float("nan"), "gain_db": 1, "q": 1, "reason": ""},
    {"op": "bell", "freq_hz": 1000, "gain_db": 1, "q": 1, "reason": "", "extra": 1},
])
def test_plan_rejects_bad_operations(op):
    with pytest.raises(ValidationError):
        plan.PartPlan(name="x", role="other", mics=[{"name": "x", "source": {"file": "a.wav", "sha256": "0" * 64}}],
                      operations=[op])


@pytest.mark.parametrize("name", ["../a.wav", "C:\\a.wav", "a/b.wav", ".."])
def test_plan_cannot_reach_other_folders(name):
    with pytest.raises(ValidationError):
        plan.SourceRef(file=name, sha256="0" * 64)


def test_every_profile_is_valid():
    for name in profiles.available("genres"):
        style = profiles.load_style(name)
        for role in get_args(plan.Role):  # its own values, or the closest instrument's with its own on top
            assert style.tendency(role).high_pass_max_hz <= 200
    for name in profiles.available("delivery"):
        profiles.load_delivery(name)
    with pytest.raises(ValueError, match="Available"):
        profiles.load_style("../x")


def test_noisy_gaps_are_mentioned_once():
    rng = np.random.default_rng(0)
    noisy = np.where(np.arange(48000 * 8) % 96000 < 48000, 0.2, 0.005)[:, None] * rng.normal(size=(48000 * 8, 1))
    (warning,) = noise_warnings([("A", analyse(noisy, 48000)), ("B", analyse(noisy * 0.5, 48000))])
    assert "A, B" in warning and noise_warnings([("C", analyse(noisy * 0, 48000))]) == []


def test_every_instrument_is_described():
    known = profiles.instruments()
    assert list(known) == list(get_args(plan.Role)) and len({x.label for x in known.values()}) == len(known)
    jazz = profiles.load_style("jazz")
    assert jazz.tendency("banjo").reverb_send_db == jazz.roles["acoustic_guitar"].reverb_send_db  # the style still counts
    assert jazz.tendency("bass").high_pass_max_hz < 40  # and so does the instrument


def test_safe_names():
    assert session.safe_name('a/b:c*"') == "a_b_c__" and session.safe_name("CON") == "_CON" and session.safe_name("..") == "_"


def test_clipping_is_reported():
    loud = np.clip(np.sin(np.arange(48000) * 0.05) * 1.5, -1, 1)[:, None]
    assert any("clipped" in w for w in track_warnings("x", analyse(loud, 48000), "PCM_24"))
    clean = loud * 0 + np.sin(np.arange(48000) * 0.05)[:, None] * 0.9
    assert analyse(clean, 48000).clipped_runs == 0
    json.dumps(analyse(clean, 48000).to_dict())


@pytest.mark.parametrize("name,subtype", [("a.flac", "PCM_24"), ("a.aiff", "PCM_24"), ("a.wav", "PCM_16")])
def test_reads_each_promised_format(tmp_path, name, subtype):
    audio = np.random.default_rng(0).uniform(-0.9, 0.9, (3000, 2))
    sf.write(tmp_path / name, audio, 48000, subtype=subtype)
    back, info = audio_io.load_audio(tmp_path / name)
    assert np.abs(back - audio).max() < 1 / 32768 and (info.sample_rate, info.channels) == (48000, 2)
