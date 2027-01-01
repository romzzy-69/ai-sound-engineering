"""The engine's side of AI-assisted mixing: describing a song, and checking what comes back.

Nothing here contacts anyone. The app sends the description to the provider the user chose and returns
the answer, which is treated as untrusted. An answer can only fill in the settings below, within the
same limits as everything else. It is never audio, code, a file or a plan.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import numpy as np
from pydantic import BeforeValidator, Field, ValidationError, create_model

from . import audio_io, parallel, profiles, report, session
from . import plan as p
from .analysis import active_mask, dynamic_spread_db, third_octave_db, THIRD_OCTAVES
from .brief import Brief, Filter, MasterAdjust, PartAdjust, tidy
from .dsp import levels
from .interpret import LIMITS
from .mastering.tone import against_records_db
from .plan import Strict

BANDS = (("under_60_hz", 0, 60), ("60_120_hz", 60, 120), ("120_250_hz", 120, 250), ("250_500_hz", 250, 500),
         ("500_hz_2_khz", 500, 2000), ("2_4_khz", 2000, 4000), ("4_8_khz", 4000, 8000), ("over_8_khz", 8000, 99999))
MEANING = {
    "level_db": "Louder or quieter than the automatic balance.",
    "presence_db": "Wide boost or cut near 2.2 kHz. More is clearer and further forward.",
    "brightness_db": "Shelf above 6 kHz.", "warmth_db": "Wide boost or cut near 220 Hz.",
    "mud_db": "Cut where this part builds up between 180 and 450 Hz.",
    "harsh_db": "Cut where this part builds up between 2.5 and 5.5 kHz.",
    "control": "Compression. -1 is none, 0 is the automatic amount, 1 is the most even.",
    "attack_ms": "How long the compressor waits. Longer lets the start of each note through, for punch.",
    "reverb_db": "More or less of the shared reverb.", "width": "Stereo width. 1 leaves it alone.",
    "pan": "Position: -1 is left, 0 is the centre, 1 is right.", "loudness_db": "Louder or quieter master.",
}
Line = Annotated[str, BeforeValidator(tidy)]


class BadProposal(ValueError):
    """The answer does not fit the rules. The message says why, so the AI can be asked once more."""


def _optional(model: type[Strict], name: str) -> type[Strict]:
    """The same fields and limits, where leaving one out means "as it is now"."""
    return create_model(name, __base__=Strict, **{
        key: (Annotated[float | None, Field(description=MEANING[key], **{
            k: getattr(m, k) for m in info.metadata for k in ("ge", "le") if hasattr(m, k)})], None)
        for key, info in model.model_fields.items()})


PartWish, MasterWish = _optional(PartAdjust, "PartWish"), _optional(MasterAdjust, "MasterWish")


class PartProposal(Strict):
    name: str
    adjust: PartWish | None = None
    filters: list[Filter] | None = Field(default=None, max_length=4, description=(
        "Extra filters for exact problems. This list replaces the part's present filters, so repeat any worth keeping."))


class Proposal(Strict):
    parts: list[PartProposal] = Field(default_factory=list, max_length=64, description="Only the parts that change.")
    master: MasterWish | None = None
    reverb_db: float | None = Field(default=None, ge=-12, le=10, description="The shared reverb of the whole mix.")
    dry: bool | None = Field(default=None, description="True removes all reverb.")
    style: str | None = Field(default=None, description="Only when the user asks for another style.")
    questions: list[Line] = Field(default_factory=list, max_length=3, description=(
        "Only when the request cannot be understood without an answer. Nothing is changed until the user replies."))
    cannot: list[Line] = Field(default_factory=list, max_length=5, description=(
        "Each thing the user asked for that these settings cannot do, in one short plain sentence."))


def schema(brief: Brief) -> dict:
    """The form the AI fills in, using only the JSON Schema words every provider supports."""
    full = Proposal.model_json_schema()

    def plain(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return plain({**full["$defs"][node["$ref"].rsplit("/", 1)[1]], **{k: v for k, v in node.items() if k != "$ref"}})
        if "anyOf" in node:  # "a number or nothing": leaving it out already means nothing
            [only] = [x for x in node["anyOf"] if x.get("type") != "null"]
            return plain({**only, **{k: v for k, v in node.items() if k != "anyOf"}})
        out = {k: v for k, v in node.items() if k in ("type", "description", "enum", "minimum", "maximum", "maxItems",
                                                      "required", "additionalProperties")}
        if "properties" in node:
            out["properties"] = {k: plain(v) for k, v in node["properties"].items()}
        if "items" in node:
            out["items"] = plain(node["items"])
        return out

    made = plain(full)
    made["properties"]["parts"]["items"]["properties"]["name"]["enum"] = [x.name for x in brief.parts]
    made["properties"]["style"]["enum"] = profiles.available("genres")
    return made


def read(raw: dict, brief: Brief) -> Proposal:
    try:
        found = Proposal.model_validate(raw)
    except ValidationError as exc:
        raise BadProposal("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:8])) from None
    names = [x.name.casefold() for x in found.parts]
    known = {x.name.casefold() for x in brief.parts}
    if unknown := [x.name[:80] for x in found.parts if x.name.casefold() not in known]:
        raise BadProposal(f"parts: there is no part called {', '.join(unknown)}")
    if len(set(names)) < len(names):
        raise BadProposal("parts: each part may be listed once")
    if found.style is not None and found.style not in profiles.available("genres"):
        raise BadProposal("style: unknown style")
    return found


def apply(proposal: Proposal, brief: Brief) -> Brief:
    """The brief with the proposed values in place. Checked again as a whole."""
    data, wishes = brief.model_dump(), {x.name.casefold(): x for x in proposal.parts}
    given = proposal.model_dump(exclude_none=True)
    data.update({k: given[k] for k in ("reverb_db", "dry", "style") if k in given})
    data["master"].update(given.get("master", {}))
    for part in data["parts"]:
        if wish := wishes.get(part["name"].casefold()):
            part["adjust"].update(wish.adjust.model_dump(exclude_none=True) if wish.adjust else {})
            if wish.filters is not None:
                part["filters"] = [f.model_dump() for f in wish.filters]
    try:
        return Brief.model_validate(data)
    except ValidationError as exc:
        raise BadProposal("; ".join(e["msg"] for e in exc.errors()[:5])) from None


def changes(old: Brief, new: Brief) -> list[str]:
    """What really differs, worked out here rather than taken from the AI's own account."""
    told = [f"Style: {new.style}"] if new.style != old.style else []
    if new.dry != old.dry:
        told.append("Whole mix: no reverb" if new.dry else "Whole mix: reverb back on")

    def compare(who: str, axis: str, before: float, after: float) -> None:
        if moved := round(after - before, 2):
            _, up, down = LIMITS[axis]
            size = "" if axis in ("control", "width") else f" by {abs(moved):.1f} dB"
            words = {"mud": "muddiness cut less", "harsh": "harshness cut less"}.get(axis, up) if moved > 0 else down
            told.append(f"{who}: {words}{size}")

    for a, b in zip(old.parts, new.parts, strict=True):
        for axis in LIMITS:
            key = axis if axis in ("control", "width") else f"{axis}_db"
            compare(b.name, axis, getattr(a.adjust, key), getattr(b.adjust, key))
        if b.adjust.attack_ms != a.adjust.attack_ms:
            told.append(f"{b.name}: compressor waits {b.adjust.attack_ms:.0f} ms before it acts on each note")
        if b.adjust.pan != a.adjust.pan:
            pan = b.adjust.pan
            told.append(f"{b.name}: moved to the {'centre' if abs(pan) < 0.01 else f'{"left" if pan < 0 else "right"} ({abs(pan) * 100:.0f}%)'}")
        told += [f"{b.name}: {f.words}" for f in b.filters if f not in a.filters]
        told += [f"{b.name}: removed “{f.words}”" for f in a.filters if f not in b.filters]
    compare("Whole mix", "reverb", old.reverb_db, new.reverb_db)
    for axis, key in (("level", "loudness_db"), ("brightness", "brightness_db"), ("warmth", "warmth_db"), ("control", "control")):
        compare("Whole mix", axis, getattr(old.master, key), getattr(new.master, key))
    return told


def _tone(audio: np.ndarray, rate: int) -> dict[str, int]:
    """Energy by region, in dB against the sound's own total."""
    power = 10 ** (third_octave_db(audio, rate) / 10)
    return {name: max(-60, round(10 * np.log10(max(power[(THIRD_OCTAVES >= low) & (THIRD_OCTAVES < high)].sum(), 1e-12)
                                               / max(power.sum(), 1e-12))))
            for name, low, high in BANDS}


def _against_records(audio: np.ndarray, rate: int, darker_db: float) -> dict[str, int]:
    """How much more or less of each region there is than in finished records."""
    off = against_records_db(audio, rate, darker_db)
    return {name: round(float(off[chosen].mean())) for name, low, high in BANDS
            if (chosen := (THIRD_OCTAVES >= low) & (THIRD_OCTAVES < high)).any()}


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def describe(folder: Path, number: int, say: Callable[[str, float], None] = session.quiet) -> dict:
    """What an AI needs to know about a version, in numbers. No audio, and no file, folder or song name."""
    brief, home = session.load_brief(folder, number), folder / f"v{number:03d}"
    plan = p.SessionPlan.model_validate_json((home / "plan.json").read_text("utf-8"))
    about = json.loads((home / "version.json").read_text("utf-8"))
    measured = json.loads((home / "report.json").read_text("utf-8"))["measurements"]
    mix = measured["Mix (unmastered)"]
    files = {x.name: [t["file"] for t in about["tracks"] if t["part"] == x.name] for x in brief.parts}
    roles = profiles.instruments()
    say("Measuring the song", 0.05)

    def one(part, planned) -> dict:
        audio, rate = None, plan.mix.sample_rate
        for name in files[part.name]:
            track, _ = audio_io.load_audio(home / name)
            audio = track if audio is None else audio + track
        loudness = levels.integrated_loudness(audio, rate)
        told = {"name": part.name, "instrument": roles[part.role].label if part.role != "other" else "not stated",
                "in_front": part.focus, "microphones": len(part.mics)}
        if loudness is None:
            return {**told, "silent": True}
        return {**told, "loudness_against_mix_lu": _round(loudness - mix["integrated_lufs"]),
                "peak_above_loudness_db": _round(levels.sample_peak_db(audio) - loudness),
                "loud_to_typical_db": _round(dynamic_spread_db(audio, rate)),
                "plays_percent_of_song": round(100 * float(active_mask(audio, rate).mean())),
                "tone_db": _tone(audio, rate), "position": planned.pan,
                "processing_now": [report.describe(op) for op in planned.operations],
                "settings_now": part.adjust.model_dump(exclude_none=True),
                "filters_now": [f.model_dump() for f in part.filters]}

    parts = parallel.each(one, brief.parts, plan.mix.parts, done=lambda count: say(
        "Measuring the song", 0.05 + 0.75 * count / len(brief.parts)))
    whole, rate = audio_io.load_audio(home / "Mix (unmastered).wav")[0], plan.mix.sample_rate
    keep = ("integrated_lufs", "loudness_range_lu", "true_peak_dbtp", "stereo_correlation", "mono_loss_lu")
    song = {
        "style": brief.style, "style_means": profiles.load_style(brief.style).description,
        "length_s": round(about["duration_s"]), "parts": parts,
        "mix": {**{k: _round(mix[k]) for k in keep}, "tone_db": _tone(whole, rate),
                "against_finished_records_db": _against_records(whole, rate, profiles.load_style(brief.style).darker_db)},
        "master": {k: _round(measured["Master"][k]) for k in keep},
        "whole_mix_settings_now": {"reverb_db": brief.reverb_db, "dry": brief.dry, "master": brief.master.model_dump()},
    }
    if about["request"]:
        song["last_request"] = {"words": about["request"], "changes": about["changes"]}
    say("Measuring the song", 0.85)
    return {"song": song, "schema": schema(brief)}
