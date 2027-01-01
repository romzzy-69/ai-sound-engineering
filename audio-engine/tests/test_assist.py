"""AI-assisted mixing without any AI: hand-written answers, good, clumsy and hostile."""

import ast
import json
from pathlib import Path

import numpy as np
import pytest
from helpers import create, pair, plan_in_memory, save
from synth import lead, rhythm

import aimix_engine
from aimix_engine import assist, session
from aimix_engine.brief import Brief, PartBrief

RATE = 48000


def brief(*names):
    return Brief(parts=[PartBrief(name=n, role="other", mics=[{"name": n, "source": {"file": "x.wav", "sha256": "0" * 64}}])
                        for n in names])


def told(raw, old):
    return assist.changes(old, assist.apply(assist.read(raw, old), old))


@pytest.fixture(scope="module")
def song(tmp_path_factory):
    root = tmp_path_factory.mktemp("assist")
    parts = pair(save(root / "Secret Band Name", rhythm=(rhythm(5), RATE), lead=(lead(5), RATE)))
    for x in parts:
        x.files[0].name = f"{x.files[0].name} SecretFileName"
    create(parts, root / "Secret Song Name", style="rock")
    return root / "Secret Song Name"


def test_the_engine_has_no_way_to_reach_a_network_or_an_ai():
    banned = {"socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp", "websockets", "ftplib", "smtplib",
              "openai", "anthropic", "google", "torch", "tensorflow", "transformers"}
    for file in Path(aimix_engine.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text("utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else []
            assert not banned & {n.split(".")[0] for n in names}, file


def test_a_description_has_measurements_but_no_names_of_files_or_songs(song):
    found = assist.describe(song, 1)
    text = json.dumps(found)
    assert "Secret" not in text and ".wav" not in text and str(song.parent.name) not in text
    lead_part = next(x for x in found["song"]["parts"] if x["name"] == "Lead Guitar")
    assert lead_part["in_front"] and lead_part["tone_db"]["500_hz_2_khz"] > lead_part["tone_db"]["under_60_hz"]
    assert -30 < lead_part["loudness_against_mix_lu"] < 0
    assert len(text) < 12000


def test_the_form_uses_only_simple_words_and_the_songs_own_parts():
    form = assist.schema(brief("Bass", "Banjo"))
    text = json.dumps(form)
    assert not any(f'"{w}"' in text for w in ("$ref", "$defs", "anyOf", "default", "const", "title", "pattern"))
    part = form["properties"]["parts"]["items"]
    assert part["properties"]["name"]["enum"] == ["Bass", "Banjo"] and part["required"] == ["name"]
    assert part["properties"]["adjust"]["properties"]["mud_db"] == {
        "type": "number", "minimum": -6, "maximum": 0, "description": assist.MEANING["mud_db"]}


def test_changes_are_worked_out_by_comparing():
    old = brief("Bass", "Banjo")
    raw = {"reverb_db": 2, "master": {"loudness_db": 1}, "parts": [{"name": "bass", "adjust": {
        "level_db": 1.5, "control": -0.5, "attack_ms": 45, "pan": -0.3, "warmth_db": None}, "filters": [
            {"op": "bell", "freq_hz": 800, "gain_db": 2, "reason": "Attack\n\x07of the string"}]}]}
    assert told(raw, old) == [
        "Bass: louder by 1.5 dB", "Bass: more natural and dynamic", "Bass: compressor waits 45 ms before it acts on each note",
        "Bass: moved to the left (30%)", "Bass: +2.0 dB around 800 Hz", "Whole mix: more reverb by 2.0 dB",
        "Whole mix: louder by 1.0 dB"]
    new = assist.apply(assist.read(raw, old), old)
    assert new.parts[0].filters[0].reason == "Attack of the string" and new.parts[1] == old.parts[1]
    assert told({}, new) == [] and told(raw, new) == []  # the values are wishes, not steps, so they never pile up
    assert told({"parts": [{"name": "Bass", "filters": []}]}, new) == ["Bass: removed “+2.0 dB around 800 Hz”"]


@pytest.mark.parametrize("raw", [
    {"parts": [{"name": "Tuba"}]}, {"parts": [{"name": "Bass"}, {"name": "bass"}]},
    {"parts": [{"name": "Bass", "adjust": {"level_db": 99}}]}, {"parts": [{"name": "Bass", "adjust": {"level_db": float("nan")}}]},
    {"parts": [{"name": "Bass", "file": "C:/Windows/system32"}]}, {"command": "del *"}, {"style": "../../secrets"},
    {"parts": [{"name": "Bass", "filters": [{"op": "pitch_shift", "freq_hz": 100}]}]},
    {"parts": [{"name": "Bass", "filters": [{"op": "low_pass", "freq_hz": 200}]}]},
    {"parts": [{"name": "Bass", "filters": [{"op": "bell", "freq_hz": 100, "gain_db": 4}] * 3}]},
    {"parts": [{"name": "Bass", "filters": [{"op": "bell", "freq_hz": 100}] * 5}]},
    {"master": {"ceiling_dbtp": 3}}, {"questions": ["?"] * 9}, {"parts": "all"}])
def test_answers_that_break_the_rules_are_refused(raw):
    with pytest.raises(assist.BadProposal):
        told(raw, brief("Bass"))


def test_proposed_settings_reach_the_plan():
    def compressor(adjust):
        uneven = rhythm(8) * np.repeat([0.1, 1.0, 0.1, 1.0], 2 * RATE)[:, None]
        plan, _, _ = plan_in_memory(("Bass", "bass", [("close", uneven)], adjust))
        return next((op for op in plan.parts[0].operations if op.op == "compressor" and op.ratio == 2.5), None)

    usual, slow = compressor({"control": 1}), compressor({"control": 1, "attack_ms": 70})
    assert usual and slow and slow.attack_ms == 70 != usual.attack_ms


def test_an_assisted_version_is_ordinary_and_repeatable(song):
    old = session.load_brief(song, 1)
    raw = {"parts": [{"name": "Rhythm Guitar", "filters": [{"op": "bell", "freq_hz": 400, "gain_db": -4, "reason": "Boxy"}]}]}
    new = assist.apply(assist.read(raw, old), old)
    made = session.make_version(new, song, parent=1, request="less boxy", changes=assist.changes(old, new),
                                assisted={"provider": "Test", "model": "none", "proposal": raw})
    folder = song / f"v{made:03d}"
    assert json.loads((folder / "version.json").read_text("utf-8"))["assisted"]["model"] == "none"
    assert "AI suggestion: Boxy" in (folder / "report.md").read_text("utf-8")
    again = session.render_plan(folder / "plan.json", song)
    assert (song / f"v{again:03d}" / "Master.wav").read_bytes() == (folder / "Master.wav").read_bytes()
    assert np.isfinite(session.versions(song)[-1]["levels"]["master"]["lufs"])
