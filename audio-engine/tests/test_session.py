import json
import shutil

import numpy as np
import pytest
import soundfile as sf
from helpers import RATE, create, pair, part, read, save
from scipy.signal import correlate
from synth import lead, rhythm

from aimix_engine import audio_io, identify, interpret, session
from aimix_engine.dsp import levels


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = tmp_path_factory.mktemp("session")
    source = save(root / "in", rhythm=(rhythm(), RATE), lead=(lead(), RATE))
    hashes = {f.name: audio_io.file_sha256(f) for f in source.iterdir()}
    return source, hashes, root / "song", create(pair(source), root / "song", style="rock")


def report(out):
    return json.loads((out / "report.json").read_text("utf-8"))


def test_all_deliverables_exist(made):
    _, _, folder, out = made
    found = {f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file() and "v002" not in str(f)}
    assert found == {"Originals/rhythm.wav", "Originals/lead.wav"} | {f"v001/{n}" for n in (
        "Master.wav", "Mix (unmastered).wav", "Processed tracks/01 rhythm.wav", "Processed tracks/02 lead.wav",
        "Effect returns/Reverb.wav", "plan.json", "brief.json", "version.json", "timeline.json", "report.json", "report.md",
        "Blind test/1.wav", "Blind test/2.wav", "Blind test/3.wav", "Blind test/Start blind test.html")}
    listed = session.versions(folder)[0]
    assert all((out / t["file"]).exists() and (folder / "Originals" / t["original"]).exists() for t in listed["tracks"])
    assert all((out / f).exists() for f in listed["returns"])
    assert all(t["listen"] == f"Originals/{t['original']}" for t in listed["tracks"])  # no needless copies


def test_originals_are_untouched(made):
    source, hashes, folder, _ = made
    for name, digest in hashes.items():
        assert audio_io.file_sha256(source / name) == digest == audio_io.file_sha256(folder / "Originals" / name)


def test_parts_add_up_to_the_mix(made):
    out = made[3]
    parts = [read(f) for d in ("Processed tracks", "Effect returns") for f in (out / d).iterdir()]
    assert np.abs(sum(parts) - read(out / "Mix (unmastered).wav")).max() < 4 / 2**23


def test_processed_tracks_stay_aligned(made):
    source, _, _, out = made
    for name, number in (("rhythm", "01"), ("lead", "02")):
        a, b = read(source / f"{name}.wav")[:, 0], read(out / "Processed tracks" / f"{number} {name}.wav").sum(axis=1)
        lag = int(np.argmax(correlate(b[: a.size], a, method="fft"))) - (a.size - 1)
        assert abs(lag) <= 3, f"{name} moved by {lag} samples"


def test_levels_are_as_promised(made):
    out = made[3]
    master, mix = read(out / "Master.wav"), read(out / "Mix (unmastered).wav")
    assert levels.true_peak_db(master) <= -1.0 and levels.true_peak_db(mix) <= -5.99
    assert -14.5 <= levels.integrated_loudness(master, RATE) <= -13.9  # "Natural" aims at what streaming services play at
    tracks = [levels.integrated_loudness(read(f), RATE) for f in sorted((out / "Processed tracks").iterdir())]
    assert 1.9 <= tracks[1] - tracks[0] <= 4.0  # rock: lead 2 LU above rhythm, plus the space made for it and its own lift


def test_blind_test_is_loudness_matched(made):
    loudness = [levels.integrated_loudness(read(f), RATE) for f in sorted((made[3] / "Blind test").glob("*.wav"))]
    assert max(loudness) - min(loudness) < 0.05


def test_same_plan_gives_identical_files(made):
    _, _, folder, out = made
    again = folder / f"v{session.render_plan(out / 'plan.json', folder):03d}"
    assert again != out
    for f in out.rglob("*.wav"):
        assert f.read_bytes() == (again / f.relative_to(out)).read_bytes(), f.name


def test_changed_recording_is_refused(made, tmp_path):
    shutil.copytree(made[2], tmp_path / "song")
    sf.write(tmp_path / "song" / "Originals" / "lead.wav", lead(seed=9), RATE)
    with pytest.raises(audio_io.AudioFileError, match="changed"):
        session.render_plan(tmp_path / "song" / "v001" / "plan.json", tmp_path / "song")


def test_mastering_choice_does_not_touch_tracks(made, tmp_path):
    source, _, _, out = made
    loud = create(pair(source), tmp_path / "song", style="rock", delivery="loud")
    for f in list((out / "Processed tracks").iterdir()) + [out / "Mix (unmastered).wav"]:
        assert f.read_bytes() == (loud / f.relative_to(out)).read_bytes()
    assert levels.integrated_loudness(read(loud / "Master.wav"), RATE) > levels.integrated_loudness(
        read(out / "Master.wav"), RATE) + 1


def test_revision_changes_what_was_asked_and_can_be_undone(made, tmp_path):
    folder = tmp_path / "song"
    shutil.copytree(made[2], folder)
    for extra in session.version_numbers(folder)[1:]:
        shutil.rmtree(folder / f"v{extra:03d}")

    def gap(number):
        r, l = (levels.integrated_loudness(read(f), RATE) for f in sorted((folder / f"v{number:03d}" / "Processed tracks").iterdir()))
        return l - r

    first = session.load_brief(folder, 1)
    asked = interpret.interpret("lead 2 dB louder", first)
    two = session.make_version(asked.brief, folder, parent=1, request="lead 2 dB louder", changes=asked.changes)
    assert gap(two) - gap(1) == pytest.approx(2, abs=0.05)
    back = session.make_version(interpret.interpret("lead 2 dB quieter", asked.brief).brief, folder, parent=two)
    for f in (folder / "v001").rglob("*.wav"):  # nothing piled up along the way
        assert f.read_bytes() == (folder / f"v{back:03d}" / f.relative_to(folder / "v001")).read_bytes()
    history = session.versions(folder)
    assert [v["parent"] for v in history] == [None, 1, two] and history[1]["request"] == "lead 2 dB louder"


def test_mixed_formats_lengths_and_offset(tmp_path):
    wide = np.hstack([rhythm(8, 44100, 3), rhythm(8, 44100, 4)])
    source = save(tmp_path / "in", rhythm=(wide, 44100), lead=(lead(5, 96000), 96000))
    parts = [pair(source)[0], part("Lead Guitar", "lead_guitar", (source / "lead.wav", "close", 6.0))]
    out = create(parts, tmp_path / "song")
    shapes = {(sf.info(f).frames, sf.info(f).samplerate, sf.info(f).channels)
              for f in out.rglob("*.wav") if "Blind" not in str(f)}
    assert shapes == {(14 * 96000, 96000, 2)}  # 6 s offset + 5 s lead + 3 s tail
    track = read(out / "Processed tracks" / "02 lead.wav")
    assert not track[: 6 * 96000].any() and track[7 * 96000 :].any()
    for track in session.versions(tmp_path / "song")[0]["tracks"]:  # the app can play every original
        heard = sf.info(tmp_path / "song" / track["listen"])
        assert (heard.samplerate, heard.format) == (96000, "WAV")
    stereo = read(out / "Processed tracks" / "01 rhythm.wav")
    assert np.corrcoef(stereo[: 7 * 96000].T)[0, 1] < 0.9  # still stereo


def test_silent_and_single_tracks(tmp_path):
    source = save(tmp_path / "in", rhythm=(rhythm(5), RATE), lead=(np.zeros((RATE * 5, 1)), RATE))
    out = create(pair(source), tmp_path / "song", dry=True)
    assert any("silent" in w for w in report(out)["warnings"]) and not (out / "Effect returns").exists()
    assert not read(out / "Processed tracks" / "02 lead.wav").any()
    create(pair(source)[:1], tmp_path / "solo")
    with pytest.raises(ValueError, match="silent"):
        create(pair(source)[1:], tmp_path / "nothing")


def test_failure_and_cancel_leave_nothing_half_finished(tmp_path, monkeypatch):
    source = save(tmp_path / "in", rhythm=(rhythm(3), RATE), lead=(lead(3), RATE))
    brief = session.import_parts(pair(source), tmp_path / "song")

    def cancel(stage, _done):
        if stage.startswith("Preparing"):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        session.make_version(brief, tmp_path / "song", say=cancel)
    assert [f.name for f in (tmp_path / "song").iterdir()] == ["Originals"]
    (tmp_path / "song" / "v001.partial").mkdir()  # as if the computer lost power
    assert session.make_version(brief, tmp_path / "song") == 1
    assert {f.name for f in (tmp_path / "song").iterdir()} == {"Originals", "v001"}


def test_suggestions_group_mics_and_name_parts(tmp_path):
    a, b = lead(6, start_s=0), rhythm(6)
    far = np.vstack([np.zeros((90, 1)), a[:-90]]) * 0.5 + np.random.default_rng(0).normal(0, 0.004, a.shape)
    source = save(tmp_path / "in", **{"01_SaxophoneCloseMic1": (a, RATE), "02_SaxophoneFarMic1": (far, RATE),
                                      "03_AcousticGtrDI": (b, RATE)})
    parts, details, _ = identify.suggest(sorted(source.iterdir()))
    assert [(x.name, x.role, x.focus, [f.mic for f in x.files]) for x in parts] == [
        ("Saxophone", "saxophone", True, ["close", "far"]), ("Acoustic Guitar", "acoustic_guitar", False, ["di"])]
    assert [d["name"] for d in details] == ["Saxophone Close Mic 1", "Saxophone Far Mic 1", "Acoustic Gtr DI"]


def test_musicians_in_one_room_stay_apart(tmp_path):
    """Every mic hears everyone, so names that disagree must win over sounds that agree."""
    def heard(own, others, seed):
        return own + 0.6 * others + np.random.default_rng(seed).normal(0, 0.002, own.shape)

    a, b = lead(6, start_s=0), rhythm(6)
    source = save(tmp_path / "in", **{
        "Banjo-CU29": (heard(a, b, 0), RATE), "Mandolin-251": (heard(b, a, 1), RATE), "Bass-DI": (rhythm(6, seed=3), RATE),
        "Bass-M60": (rhythm(6, seed=3) * 0.5, RATE), "Piano L": (a, RATE), "Piano R": (heard(a, 0 * a, 2), RATE)})
    stages = []
    parts, _, _ = identify.suggest(sorted(source.iterdir()), lambda stage, done: stages.append(done))
    assert {x.name: [f.mic for f in x.files] for x in parts} == {
        "Banjo": ["close"], "Mandolin": ["close"], "Bass": ["di", "close"], "Piano L": ["close"], "Piano R": ["close"]}
    assert stages == sorted(stages) and stages[0] == 0 and stages[-1] == 1 and len(stages) > 6


@pytest.mark.parametrize("name,role", [
    ("Rhythm Guitar", "rhythm_guitar"), ("lead_gtr_02", "lead_guitar"), ("LeadGuitar", "lead_guitar"), ("AcGtr", "acoustic_guitar"),
    ("ElecGtr1", "rhythm_guitar"), ("LeadVox", "vocals"), ("Kick In", "kick"),
    ("Bass Guitar", "bass"), ("Bass-Active DI", "bass"), ("Bass Drum", "kick"), ("Upright Bass", "double_bass"),
    ("Synth Bass", "bass"), ("Vocals-Banjo-Proto", "vocals"), ("BGV L", "backing_vocals"), ("Harmony Guitar", "rhythm_guitar"),
    ("Electric Piano", "keyboard"), ("Fiddle", "violin"), ("OH_R", "cymbals"), ("Tom1", "toms"), ("Drums Room", "drum_kit"),
    ("Room-AR70", "room"), ("Banjo Room", "banjo"), ("Audio 1", "other"),
    ("guitar_electric_lead", "lead_guitar"), ("Guitar Lead", "lead_guitar"), ("GtrLead", "lead_guitar"), ("EGtr Solo", "lead_guitar"),
    ("Lead Electric Guitar", "lead_guitar"), ("Gtr 2 Solo", "lead_guitar"), ("Guitar DI Lead", "lead_guitar"),
    ("guitar_electric_rhythm_l", "rhythm_guitar"), ("guitar_leader", "rhythm_guitar"),
    ("bass_guitar_lead", "bass"), ("BassGtrSolo", "bass"), ("ac_gtr_lead", "acoustic_guitar"), ("ac_gtr_2_solo", "acoustic_guitar"),
    ("guitar_acoustic_solo", "acoustic_guitar"), ("guitar_lead_vox", "vocals"), ("synth_lead", "keyboard"), ("keys_solo", "keyboard")])
def test_names_are_read_sensibly(name, role):
    from pathlib import Path

    assert identify._named(identify.words(Path(f"{name}.wav")))[0] == role


@pytest.mark.parametrize("name,label,sure", [
    ("guitar_electric_lead", "Lead Guitar", True), ("Gtr Lead L", "Lead Guitar L", True),
    ("Rhythm Electric Guitar", "Rhythm Guitar", True), ("Electric Guitar", "Guitar", False), ("Guitar 2", "Guitar", False)])
def test_only_unclear_guitars_are_asked_about(name, label, sure):
    from pathlib import Path

    assert identify._named(identify.words(Path(f"{name}.wav")))[1:] == (label, sure)
