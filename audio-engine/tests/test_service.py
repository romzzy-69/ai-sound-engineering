"""Talks to the real engine process, exactly as the desktop app does."""

import json
import subprocess
import sys
import time

import numpy as np
import pytest
import soundfile as sf
from helpers import RATE, save
from synth import lead, rhythm

from aimix_engine import audio_io, session
from aimix_engine.dsp import levels


class Engine:
    def __init__(self):
        self.process = subprocess.Popen([sys.executable, "-m", "aimix_engine.cli", "serve"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.next = 0

    def send(self, method, **params):
        self.next += 1
        self.raw(json.dumps({"id": self.next, "method": method, "params": params}))
        return self.next

    def raw(self, line):
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()

    def read(self):
        return json.loads(self.process.stdout.readline())

    def call(self, method, **params):
        id_, stages = self.send(method, **params), []
        while True:
            message = self.read()
            assert message["id"] == id_
            if "progress" not in message:
                return message.get("result"), message.get("error"), stages
            stages.append(message["progress"]["done"])


@pytest.fixture(scope="module")
def engine():
    engine = Engine()
    yield engine
    engine.process.stdin.close()
    assert engine.process.wait(10) == 0  # leaves by itself when the app goes


@pytest.fixture(scope="module")
def project(engine, tmp_path_factory):
    root = tmp_path_factory.mktemp("sérvice ü")  # paths are not always plain English
    source = save(root / "in", RhythmGuitar=(rhythm(5), RATE), LeadGuitar=(lead(5), RATE))
    found, error, _ = engine.call("suggest", paths=[str(f) for f in sorted(source.iterdir())])
    assert not error and {p["role"] for p in found["parts"]} == {"lead_guitar", "rhythm_guitar"}
    parts = [{k: p[k] for k in ("name", "role", "focus", "files")} for p in found["parts"]]
    made, error, stages = engine.call("create", folder=str(root / "song"), parts=parts, style="rock", request="less reverb")
    assert not error and made == {"version": 1} and stages == sorted(stages) and stages[-1] == 1
    return root / "song", parts


def test_revise_open_and_report(engine, project):
    folder, _ = project
    checked, _, _ = engine.call("check_request", folder=str(folder), version=1, request="lead louder")
    assert checked == {"changes": ["Lead Guitar: louder by 1.5 dB"], "questions": []}
    made, error, _ = engine.call("revise", folder=str(folder), version=1, request="lead louder")
    assert not error
    opened, _, _ = engine.call("open", folder=str(folder))
    assert opened["versions"][made["version"] - 1]["changes"] == ["Lead Guitar: louder by 1.5 dB"]
    told, _, _ = engine.call("report", folder=str(folder), version=1)
    assert told["report"]["measurements"]["Master"]["true_peak_dbtp"] <= -1
    shapes = {p["name"]: np.array(p["level"]) for p in told["timeline"]["parts"]}
    assert all(s.size == 800 and s.max() > 0 and s[-100:].max() < 0.01 for s in shapes.values())  # quiet in the tail


def test_unclear_requests_render_nothing(engine, project):
    folder, _ = project
    before = sorted(folder.iterdir())
    _, error, _ = engine.call("revise", folder=str(folder), version=1, request="guitar louder")
    assert error["kind"] == "unclear" and "Which one" in error["message"] and sorted(folder.iterdir()) == before


def test_an_unclear_first_request_copies_nothing(engine, project, tmp_path):
    _, error, _ = engine.call("create", folder=str(tmp_path / "new"), parts=project[1], request="guitar louder")
    assert error["kind"] == "unclear" and not (tmp_path / "new").exists()


def test_reading_reports_progress_and_can_be_stopped(engine, tmp_path):
    source = save(tmp_path / "in", **{f"Audio {i}": (np.tile(rhythm(8, seed=i), (12, 1)), RATE) for i in range(12)})
    paths = [str(f) for f in sorted(source.iterdir())]
    id_ = engine.send("suggest", paths=paths)
    while "progress" not in (message := engine.read()) or message["progress"]["done"] == 0:
        pass
    assert "of 12 done" in message["progress"]["stage"]
    engine.raw(json.dumps({"id": 999, "method": "cancel", "params": {"id": id_}}))
    started = time.perf_counter()
    while "progress" in (message := engine.read()):
        pass
    assert message["error"]["kind"] == "cancelled" and time.perf_counter() - started < 4
    found, error, stages = engine.call("suggest", paths=paths[:2])  # and it works again afterwards
    assert not error and len(found["files"]) == 2 and stages == sorted(stages)


def test_cancel_is_quick_and_leaves_nothing(engine, project, tmp_path):
    source = save(tmp_path / "in", r=(np.tile(rhythm(), (12, 1)), RATE), l=(np.tile(lead(), (12, 1)), RATE))
    parts = [{"name": n, "role": "other", "files": [{"path": str(source / f"{n}.wav"), "name": n}]} for n in "rl"]
    id_ = engine.send("create", folder=str(tmp_path / "song"), parts=parts)
    while engine.read().get("progress", {}).get("stage") != "Deciding how to mix":
        pass
    time.sleep(0.5)
    started = time.perf_counter()
    engine.raw(json.dumps({"id": 999, "method": "cancel", "params": {"id": id_}}))
    while "error" not in (message := engine.read()):
        pass
    took = time.perf_counter() - started
    assert message["error"]["kind"] == "cancelled" and took < 4, f"took {took:.1f} s"
    assert [f.name for f in (tmp_path / "song").iterdir()] == ["Originals"]
    assert engine.call("hello")[0]["version"]  # still healthy


def test_export_converts_and_never_replaces(engine, project, tmp_path):
    folder, _ = project
    ask = {"folder": str(folder), "version": 1, "destination": str(tmp_path), "items": ["master", "tracks", "originals"]}
    first, error, _ = engine.call("export", **ask, bit_depth="16", sample_rate=44100)
    second, _, _ = engine.call("export", **ask)
    assert not error and first["folder"] != second["folder"]
    from pathlib import Path

    small, same = Path(first["folder"]), Path(second["folder"])
    info = sf.info(small / "Master.wav")
    assert (info.samplerate, info.subtype) == (44100, "PCM_16")
    assert levels.true_peak_db(audio_io.load_audio(small / "Master.wav")[0]) <= -0.95
    assert (same / "Master.wav").read_bytes() == (folder / "v001" / "Master.wav").read_bytes()
    assert len(list((same / "Processed tracks").iterdir())) == 2 == len(list((same / "Originals").iterdir()))
    assert not (same / "Mix (unmastered).wav").exists()


@pytest.mark.parametrize("line", ["not json", "[]", "{}", '{"id": "x", "method": "hello"}'])
def test_nonsense_is_survived(engine, line):
    engine.raw(line)
    assert engine.read()["error"]["kind"] == "invalid"


@pytest.mark.parametrize("method,params", [
    ("nope", {}), ("open", {"folder": "relative/path"}), ("open", {"folder": "C:/x", "extra": 1}),
    ("suggest", {"paths": []}), ("report", {"folder": "C:/x", "version": 0})])
def test_bad_requests_are_rejected(engine, method, params):
    _, error, _ = engine.call(method, **params)
    assert error["kind"] == "invalid"


def test_missing_files_are_explained(engine, tmp_path):
    _, error, _ = engine.call("suggest", paths=[str(tmp_path / "gone.wav")])
    assert error["kind"] == "problem" and "gone.wav" in error["message"]


def test_assisted_changes_go_through_the_same_checks(engine, project):
    folder, _ = project
    at = {"folder": str(folder), "version": 1}
    found, error, stages = engine.call("describe", **at)
    assert not error and len(found["song"]["parts"]) == 2 and stages == sorted(stages)
    good = {"parts": [{"name": "Lead Guitar", "adjust": {"level_db": 1}}], "cannot": ["Add a violin."]}
    checked, error, _ = engine.call("check_proposal", **at, proposal=good)
    assert checked == {"changes": ["Lead Guitar: louder by 1.0 dB"], "questions": [], "cannot": ["Add a violin."]}
    _, error, _ = engine.call("check_proposal", **at, proposal={"parts": [{"name": "Lead Guitar", "adjust": {"level_db": 50}}]})
    assert error["kind"] == "proposal" and "level_db" in error["message"]
    before = sorted(folder.iterdir())
    for bad in ({}, {"parts": [{"name": "Nobody"}]}, {**good, "questions": ["Which one?"]}):
        _, error, _ = engine.call("revise_assisted", **at, proposal=bad, request="x", provider="Test", model="m")
        assert error["kind"] == "proposal" and sorted(folder.iterdir()) == before
    made, error, _ = engine.call("revise_assisted", **at, proposal=good, request="lead up", provider="Test", model="m")
    opened, _, _ = engine.call("open", folder=str(folder))
    newest = opened["versions"][-1]
    assert not error and newest["number"] == made["version"] and newest["assisted"]["provider"] == "Test"
    assert opened["versions"][0]["assisted"] is None and newest["request"] == "lead up"


def test_a_recording_the_app_cannot_play_gets_a_copy(engine, tmp_path):
    wav = save(tmp_path, a=(lead(2), RATE)) / "a.wav"
    flac, copy = tmp_path / "b.flac", tmp_path / "copies" / "b.wav"
    sf.write(flac, lead(2), RATE, subtype="PCM_24")
    assert engine.call("convert", path=str(wav), to=str(copy))[0] == {"path": str(wav)} and not copy.exists()
    for _ in range(2):
        assert engine.call("convert", path=str(flac), to=str(copy))[0] == {"path": str(copy)}
    assert np.array_equal(sf.read(copy)[0], sf.read(flac)[0])
    (tmp_path / "bad.wav").write_text("no")
    assert engine.call("convert", path=str(tmp_path / "bad.wav"), to=str(tmp_path / "c.wav"))[1]["kind"] == "problem"


def test_timeline_of_a_finished_song(engine, project):
    folder, _ = project
    shown, error, _ = engine.call("arrangement", folder=str(folder), version=1)
    assert not error and [t["clips"] for t in shown["tracks"]] == [None, None] and {x["duration_s"] for x in shown["recordings"]} == {5}
    name = shown["tracks"][0]["name"]
    made, error, _ = engine.call("rearrange", folder=str(folder), version=1, clips={name: [{"at_s": 2, "from_s": 1, "to_s": 3}]})
    assert not error
    again, _, _ = engine.call("arrangement", folder=str(folder), version=made["version"])
    assert again["tracks"][0]["clips"] == [{"at_s": 2, "from_s": 1, "to_s": 3, "file": None}] and again["tracks"][1]["clips"] is None
    track = audio_io.load_audio(folder / f"v{made['version']:03d}" / "Processed tracks" / f"01 {name}.wav")[0]
    assert np.abs(track[: 2 * RATE - 500]).max() < 1e-4 < np.abs(track[2 * RATE : 4 * RATE]).max()
    for clips, kind in (({"nobody": None}, "problem"), ({name: None}, "problem"), ({name: [{"at_s": -1, "from_s": 0, "to_s": 1}]}, "invalid")):
        assert engine.call("rearrange", folder=str(folder), version=1, clips=clips)[1]["kind"] == kind

    # A clip dragged from one track to another, which leaves the first one empty.
    other, file = shown["tracks"][1]["name"], shown["tracks"][0]["file"]
    onto = [{"at_s": 0, "from_s": 0, "to_s": 2}, {"at_s": 3, "from_s": 1, "to_s": 2, "file": file}]
    made, error, _ = engine.call("rearrange", folder=str(folder), version=1, clips={name: [], other: onto})
    assert not error
    told = session.versions(folder)[-1]
    assert told["changes"] == [f"Timeline: changed {other}", f"Timeline: removed {name}"] and len(told["tracks"]) == 1
    left, _, _ = engine.call("arrangement", folder=str(folder), version=made["version"])
    assert [c["file"] for c in left["tracks"][0]["clips"]] == [None, file] and len(left["recordings"]) == 2
    assert engine.call("rearrange", folder=str(folder), version=1, clips={name: [], other: []})[1]["kind"] == "problem"
    assert engine.call("rearrange", folder=str(folder), version=1, clips={name: [{**onto[1], "file": "no.wav"}]})[1]["kind"] == "problem"
