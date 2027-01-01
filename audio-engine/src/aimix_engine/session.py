"""Runs a whole job: import, analyse, plan, render, export, and keeps every version.

A session folder looks like this, and nothing in it is ever overwritten:

    Originals/   untouched copies of the recordings
    v001/        one complete, self-contained result
    v002/        the next one
"""

from __future__ import annotations

import json
import re
import shutil
import zlib
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import soundfile as sf

from . import __version__, audio_io, blindtest, parallel, report
from . import plan as p
from .analysis import analyse, noise_warnings, track_warnings
from .brief import Brief, MicBrief, PartBrief
from .dsp import levels, spatial
from .dsp.chain import db_gain
from .identify import PartSuggestion
from .mastering.master import plan_master, render_master
from .mixing import planner, render
from .profiles import instruments, load_delivery, load_style

Progress = Callable[[str, float], None]  # stage, and how far through the whole job (0 to 1)
SUBTYPES = {"16": "PCM_16", "24": "PCM_24", "32f": "FLOAT"}


def quiet(_stage: str, _done: float) -> None:
    pass


def safe_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:80]
    reserved = re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", cleaned, re.IGNORECASE)
    return f"_{cleaned}" if reserved or not cleaned else cleaned


def keep_original(path: Path, folder: Path) -> p.SourceRef:
    """Copy a recording into the session and prove the copy is identical."""
    digest = audio_io.file_sha256(path)
    folder.mkdir(parents=True, exist_ok=True)
    stem, suffix = safe_name(path.stem), path.suffix
    target = folder / f"{stem}{suffix}"
    if target.exists() and audio_io.file_sha256(target) != digest:
        target = folder / f"{stem} {digest[:8]}{suffix}"
    if not target.exists():
        part = target.with_name(target.name + ".part")
        shutil.copyfile(path, part)
        part.replace(target)
    if audio_io.file_sha256(target) != digest:
        raise OSError(f"The copy of {path.name} does not match the original.")
    return p.SourceRef(file=target.name, sha256=digest)


def recordings(parts: list[PartBrief]) -> dict[str, p.SourceRef]:
    """Every recording these parts play, by its name in the Originals folder."""
    mics = [m for part in parts for m in part.mics]
    return {ref.file: ref for m in mics for ref in (m.source, *(c.source for c in m.clips or [])) if ref}


def on_one_track(clips: list[tuple[p.Stretch, p.SourceRef]], own: p.SourceRef) -> dict:
    """The fields that describe a track holding these stretches. It stays `own` while that recording is still on it."""
    source = own if any(ref == own for _, ref in clips) else clips[0][1]
    return {"source": source, "offset_s": 0.0, "clips": [
        p.Clip(at_s=c.at_s, from_s=c.from_s, to_s=c.to_s, source=None if ref == source else ref) for c, ref in clips]}


def import_parts(parts: list[PartSuggestion], session: Path, **choices) -> Brief:
    """Copy the recordings in and turn confirmed suggestions into a brief."""
    kept: dict[Path, p.SourceRef] = {}

    def keep(path: Path) -> p.SourceRef:
        if path not in kept:
            kept[path] = keep_original(path, session / "Originals")
        return kept[path]

    def track(f) -> MicBrief:
        placed = on_one_track([(c, keep(getattr(c, "path", None) or f.path)) for c in f.clips], keep(f.path)) if f.clips else {
            "source": keep(f.path), "offset_s": f.offset_s}
        return MicBrief(name=f.name, mic=f.mic, **placed)

    return Brief(parts=[PartBrief(name=part.name, role=part.role, focus=part.focus, mics=[track(f) for f in part.files])
                        for part in parts], **choices)


def session_rate(rates: list[int]) -> int:
    """The highest rate in use, so no recording loses bandwidth."""
    return min(max(rates), 192000) if max(rates) >= 32000 else 44100


def version_numbers(session: Path) -> list[int]:
    return sorted(int(m.group(1)) for f in session.glob("v*") if (m := re.fullmatch(r"v(\d{3,})", f.name)))


def versions(session: Path) -> list[dict]:
    """Every finished version, oldest first."""
    return [json.loads((session / f"v{n:03d}" / "version.json").read_text("utf-8")) for n in version_numbers(session)]


def load_brief(session: Path, version: int) -> Brief:
    return Brief.model_validate_json((session / f"v{version:03d}" / "brief.json").read_text("utf-8"))


def clear_unfinished(session: Path) -> None:
    """Remove output left behind if the engine was stopped mid-render. Finished versions are never touched."""
    for folder in session.glob("v*.partial"):
        if re.fullmatch(r"v\d{3,}\.partial", folder.name):
            shutil.rmtree(folder, ignore_errors=True)


def matching_gains(sources: list[np.ndarray], tracks: list[np.ndarray], rate: int) -> list[float]:
    """Gain that makes each untouched recording as loud as its processed version, for fair comparison."""
    def one(source, track):
        have, want = (levels.integrated_loudness(a, rate) for a in (spatial.to_stereo(source), track))
        return 0.0 if have is None or want is None else round(want - have, 2)

    return parallel.each(one, sources, tracks)


def level_balanced(plan: p.MixPlan, sources: list[np.ndarray], rendered: render.MixRender,
                   gains: list[float]) -> np.ndarray:
    """The blind test's opponent: same loudness balance, but no EQ, dynamics, panning or reverb."""
    out = np.zeros_like(rendered.mix)
    for source, mic, processed, gain in zip(sources, plan.mics, rendered.tracks, gains, strict=True):
        if processed.any():
            out += spatial.to_stereo(render.on_timeline(source, mic.offset_s, plan.sample_rate, out.shape[0])) * db_gain(gain)
    return out


def timeline(plan: p.MixPlan, tracks: list[np.ndarray], bins: int = 800) -> dict:
    """How loud each instrument is through the song, for drawing. Values are linear level."""
    remaining, parts = iter(tracks), []
    edges = np.linspace(0, tracks[0].shape[0], bins + 1).astype(int)
    for part in plan.parts:
        total = np.sum([next(remaining) for _ in part.mics], axis=0)
        energy = np.concatenate([[0.0], np.cumsum(levels.channel_power(total))])
        level = np.sqrt(np.maximum(np.diff(energy[edges]), 0) / np.maximum(np.diff(edges), 1))
        parts.append({"name": part.name, "level": [round(float(v), 5) for v in level]})
    return {"parts": parts}


EXPORTS = {"master": ["Master.wav"], "mix": ["Mix (unmastered).wav"], "tracks": ["Processed tracks", "Effect returns"],
           "report": ["report.md"]}


def export(session: Path, version: int, destination: Path, items: list[str], *, bit_depth: str = "24",
           sample_rate: int | None = None) -> Path:
    """Copy chosen results to a new folder, converting them if asked. Never replaces anything."""
    source = session / f"v{version:03d}"
    if not (source / "version.json").exists():
        raise ValueError(f"There is no version {version} in this project.")
    if not destination.is_dir():
        raise ValueError(f"The folder {destination} does not exist.")
    base = f"{safe_name(session.name)} v{version:03d}"
    names = [base, *(f"{base} ({n})" for n in range(2, 1000))]
    target = next(destination / n for n in names if not (destination / n).exists())
    work = target.with_name(target.name + ".partial")
    work.mkdir()
    try:
        chosen = [f for item in items if item in EXPORTS for name in EXPORTS[item]
                  for f in ([source / name] if (source / name).is_file() else sorted((source / name).glob("*.wav")))]
        for file in chosen:
            parallel.check()
            out = work / file.relative_to(source)
            out.parent.mkdir(exist_ok=True)
            if file.suffix != ".wav":
                shutil.copyfile(file, out)
                continue
            audio, info = audio_io.load_audio(file)
            rate = sample_rate or info.sample_rate
            if rate == info.sample_rate and SUBTYPES[bit_depth] == info.subtype:
                shutil.copyfile(file, out)
                continue
            ceiling = levels.true_peak_db(audio)
            converted = audio_io.resample(audio, info.sample_rate, rate)
            if file.name == "Master.wav":  # conversion can nudge peaks up, so hold the master's own ceiling
                converted = converted * db_gain(min(0.0, ceiling - levels.true_peak_db(converted)))
            audio_io.write_wav(out, converted, rate, SUBTYPES[bit_depth])
        if "originals" in items:
            shutil.copytree(session / "Originals", work / "Originals")
        work.rename(target)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return target


def listening_copy(session: Path, mic: p.MicPlan, audio: np.ndarray, rate: int) -> str:
    """Path, inside the project, of a WAV at the session's rate that the app can play for this original.

    That is the original itself when possible. Otherwise a converted copy is made once and reused.
    """
    original = Path("Originals") / mic.source.file
    if not mic.clips and audio_io.playable(session / original) and sf.info(session / original).samplerate == rate:
        return original.as_posix()
    cuts = f" {zlib.crc32(json.dumps([c.model_dump(exclude_none=True) for c in mic.clips]).encode()):08x}" if mic.clips else ""
    copy = Path("Originals converted for listening") / f"{original.stem} {mic.source.sha256[:8]}{cuts} {rate}.wav"
    if not (session / copy).exists():
        (session / copy).parent.mkdir(exist_ok=True)
        audio_io.write_wav(session / copy, audio, rate, "FLOAT")
    return copy.as_posix()


def _load(session: Path, mics) -> list[tuple[np.ndarray, audio_io.SourceInfo]]:
    """The tracks, already cut and placed where the user asked for that."""
    def read(source: p.SourceRef):
        audio, info = audio_io.load_audio(session / "Originals" / source.file)
        if info.sha256 != source.sha256:
            raise audio_io.AudioFileError(f"'{source.file}' has changed since it was imported.")
        return audio, info

    def one(mic):
        audio, info = read(mic.source)
        others = {c.source.file: read(c.source) for c in mic.clips or [] if c.source}
        if not others:
            return audio_io.arrange(audio, info.sample_rate, mic.clips) if mic.clips else audio, info
        rate = max(i.sample_rate for _, i in [(audio, info), *others.values()])
        sounds = [audio_io.resample(a, i.sample_rate, rate) for a, i in [(audio, info), *others.values()]]
        if len({a.shape[1] for a in sounds}) > 1:
            sounds = [spatial.to_stereo(a) for a in sounds]
        return (audio_io.arrange(sounds[0], rate, mic.clips, dict(zip(others, sounds[1:], strict=True))),
                replace(info, sample_rate=rate, channels=sounds[0].shape[1]))

    return parallel.each(one, mics)


def _export(session: Path, plan: p.SessionPlan, brief: Brief | None, sources: list[np.ndarray],
            mix: render.MixRender, context: dict, history: dict, bit_depth: str, say: Progress) -> int:
    rate, subtype = plan.mix.sample_rate, SUBTYPES[bit_depth]
    say("Rendering the master", 0.7)
    master = render_master(mix.mix, plan.master, rate)

    number = max(version_numbers(session), default=0) + 1
    final = session / f"v{number:03d}"
    work = session / f"{final.name}.partial"
    clear_unfinished(session)
    work.mkdir(parents=True)
    try:
        say("Writing and checking files", 0.75)
        files = {work / "Master.wav": master, work / "Mix (unmastered).wav": mix.mix}
        for i, (mic, audio) in enumerate(zip(plan.mix.mics, mix.tracks, strict=True), 1):
            files[work / "Processed tracks" / f"{i:02d} {safe_name(mic.name)}.wav"] = audio
        if mix.reverb_return is not None:
            files[work / "Effect returns" / "Reverb.wav"] = mix.reverb_return
        parallel.each(lambda path: audio_io.write_wav(path, files[path], rate, subtype), files)
        (work / "plan.json").write_text(plan.model_dump_json(indent=2), "utf-8")
        if brief:
            (work / "brief.json").write_text(brief.model_dump_json(indent=2), "utf-8")
        say("Preparing the blind test and report", 0.85)
        gains = matching_gains(sources, mix.tracks, rate)
        untouched = level_balanced(plan.mix, sources, mix, gains)
        blindtest.write(work / "Blind test", rate, {"balance": untouched, "mix": mix.mix, "master": master})
        *results, before = parallel.each(lambda a: report.measure(a, rate), (mix.mix, master, untouched))
        measured = dict(zip(("Mix (unmastered)", "Master"), results, strict=True))
        listen = [listening_copy(session, mic, audio, rate) for mic, audio in zip(plan.mix.mics, sources, strict=True)]
        report.write(work, plan, measured, context)
        (work / "timeline.json").write_text(json.dumps(timeline(plan.mix, mix.tracks)), "utf-8")
        names = [path.relative_to(work).as_posix() for path in files]
        (work / "version.json").write_text(json.dumps({
            "number": number, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "style": plan.style,
            "delivery": plan.delivery, "duration_s": mix.mix.shape[0] / rate, "sample_rate": rate,
            "tracks": [{"name": mic.name, "part": part.name, "file": name, "original": mic.source.file, "listen": copy,
                        "offset_s": mic.offset_s, "original_gain_db": gain}
                       for (part, mic), name, gain, copy in zip([(x, m) for x in plan.mix.parts for m in x.mics],
                                                                names[2:], gains, listen)],
            "returns": names[2 + len(plan.mix.mics):], "levels": {
                key: {"lufs": v["integrated_lufs"], "peak_db": v["true_peak_dbtp"]} for key, v in
                (("master", measured["Master"]), ("mix", measured["Mix (unmastered)"]), ("originals", before))},
            **history}, indent=2), "utf-8")
        say("Finishing", 1.0)
        work.rename(final)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)  # only ever our own unfinished output
        raise
    return number


def make_version(brief: Brief, session: Path, *, parent: int | None = None, request: str = "", changes: list[str] = (),
                 assisted: dict | None = None, bit_depth: str = "24", say: Progress = quiet) -> int:
    """Plan and render a brief from the original recordings. Returns the new version's number."""
    style, delivery = load_style(brief.style), load_delivery(brief.delivery)
    say("Reading recordings", 0.02)
    mics = [m for part in brief.parts for m in part.mics]
    loaded = _load(session, mics)
    rate = session_rate([info.sample_rate for _, info in loaded])
    say("Analysing", 0.08)
    measured = parallel.each(lambda item: analyse(item[0], item[1].sample_rate), loaded)
    sources = parallel.each(lambda item: audio_io.resample(item[0], item[1].sample_rate, rate), loaded)
    warnings, details = [], []
    for mic, (_, info), m in zip(mics, loaded, measured, strict=True):
        warnings += track_warnings(mic.name, m, info.subtype)
        if info.sample_rate != rate:
            warnings.append(f"{mic.name}: converted from {info.sample_rate} to {rate} Hz to match the session.")
        details.append({"name": mic.name, "sample_rate": info.sample_rate, "channels": info.channels,
                        "format": info.subtype, "duration_s": round(info.duration_s, 3), "analysis": m.to_dict()})
    warnings += noise_warnings([(mic.name, m) for mic, m in zip(mics, measured, strict=True)])
    say("Deciding how to mix", 0.15)
    everything = iter([planner.Recording(a, m) for a, m in zip(sources, measured, strict=True)])
    recordings = [[next(everything) for _ in part.mics] for part in brief.parts]
    mix_plan, notes = planner.plan_mix(brief, recordings, rate, style, lambda stage, done: say(stage, 0.15 + 0.4 * done))
    say("Deciding how to master", 0.55)
    known = instruments()
    master_plan, master_notes = plan_master(notes.render.mix, rate, delivery, brief.master, darker_db=style.darker_db,
                                            lows=any(known[part.role].lows for part in brief.parts))
    plan = p.SessionPlan(engine_version=__version__, style=brief.style, delivery=brief.delivery, mix=mix_plan,
                         master=master_plan)
    context = {"tracks": details, "warnings": warnings + notes.warnings, "mix_decisions": notes.decisions,
               "master_decisions": master_notes, "request": request, "changes": list(changes)}
    history = {"parent": parent, "request": request, "changes": list(changes), "assisted": assisted}
    return _export(session, plan, brief, sources, notes.render, context, history, bit_depth, say)


def render_plan(plan_file: Path, session: Path, *, bit_depth: str = "24", say: Progress = quiet) -> int:
    """Render a saved (or hand-edited) plan again from the original recordings."""
    plan = p.SessionPlan.model_validate_json(plan_file.read_text("utf-8"))
    say("Reading recordings", 0.05)
    sources = [audio_io.resample(audio, info.sample_rate, plan.mix.sample_rate)
               for audio, info in _load(session, plan.mix.mics)]
    brief_file = plan_file.with_name("brief.json")
    brief = Brief.model_validate_json(brief_file.read_text("utf-8")) if brief_file.exists() else None
    note = f"Rendered from a saved plan ({plan_file.parent.name})."
    context = {"tracks": [], "warnings": [], "mix_decisions": [note], "master_decisions": [], "request": "", "changes": []}
    if plan.engine_version != __version__:
        context["warnings"].append(f"This plan was made with engine {plan.engine_version}; this is {__version__}.")
    say("Rendering the mix", 0.3)
    return _export(session, plan, brief, sources, render.render_mix(plan.mix, sources), context,
                   {"parent": None, "request": note, "changes": []}, bit_depth, say)
