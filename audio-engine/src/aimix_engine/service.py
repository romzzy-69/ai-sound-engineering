"""The engine's side of the conversation with the desktop app.

One JSON object per line over standard input and output. No network port is opened, and the engine
exits when the app closes its end. Every request is validated before anything happens.

    -> {"id": 1, "method": "suggest", "params": {"paths": ["C:/..."]}}
    <- {"id": 1, "progress": {"stage": "Analysing", "done": 0.08}}      (long jobs only)
    <- {"id": 1, "result": {...}}   or   {"id": 1, "error": {"kind": "problem", "message": "..."}}
"""

from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, Field, ValidationError

from . import __version__, assist, audio_io, identify, interpret, parallel, profiles, session
from .brief import Brief, MicBrief, PartBrief
from .plan import MicKind, Role, SourceRef, Stretch, Strict, in_order


def _absolute(path: Path) -> Path:
    if not path.is_absolute() or str(path).startswith(("\\\\.\\", "\\\\?\\")):
        raise ValueError("must be a full path")
    return path


FullPath = Annotated[Path, AfterValidator(_absolute)]
Text = Annotated[str, Field(max_length=2000)]


class Nothing(Strict):
    pass


class Suggest(Strict):
    paths: list[FullPath] = Field(min_length=1, max_length=64)


class PickedStretch(Stretch):
    path: FullPath | None = None  # another recording on the same track. None is the track's own.


class KeptStretch(Stretch):
    file: str | None = None  # the same, in a finished project: a name in its Originals folder


class FileChoice(Strict):
    path: FullPath
    name: str = Field(min_length=1, max_length=80)
    mic: MicKind = "close"
    offset_s: float = Field(default=0, ge=0, le=3600)
    clips: Annotated[list[PickedStretch] | None, Field(min_length=1, max_length=500), AfterValidator(in_order)] = None


class PartChoice(Strict):
    name: str = Field(min_length=1, max_length=80)
    role: Role
    focus: bool = False
    files: list[FileChoice] = Field(min_length=1, max_length=16)


class Create(Strict):
    folder: FullPath
    parts: list[PartChoice] = Field(min_length=1, max_length=64)
    style: str = "neutral"
    delivery: str = "conservative"
    request: Text = ""


class Folder(Strict):
    folder: FullPath


class AtVersion(Folder):
    version: int = Field(ge=1)


class Ask(AtVersion):
    request: Text


class Arrange(AtVersion):
    # By track. None plays all of its own recording from the start, and an empty list takes the track out of the song.
    clips: dict[str, Annotated[list[KeptStretch] | None, Field(max_length=500), AfterValidator(in_order)]] = Field(min_length=1, max_length=64)


class Convert(Strict):
    path: FullPath
    to: FullPath


class Proposed(AtVersion):
    proposal: dict[str, Any]


class Assist(Proposed):
    request: Text
    provider: str = Field(max_length=60)
    model: str = Field(max_length=120)


class Export(AtVersion):
    destination: FullPath
    items: list[Literal["master", "mix", "tracks", "originals", "report"]] = Field(min_length=1)
    bit_depth: Literal["16", "24", "32f"] = "24"
    sample_rate: Literal[44100, 48000, 88200, 96000] | None = None


class Unclear(ValueError):
    """The request needs an answer from the user before anything is rendered."""


def hello(_: Nothing, _say) -> dict:
    def described(kind, load):
        return [{"id": n, "description": load(n).description} for n in profiles.available(kind)]

    return {"version": __version__, "styles": described("genres", profiles.load_style),
            "deliveries": described("delivery", profiles.load_delivery), "mics": get_args(MicKind),
            "roles": [{"id": x.id, "label": x.label, "name": x.called, "group": x.group}
                      for x in profiles.instruments().values()]}


def suggest(params: Suggest, say) -> dict:
    parts, details, warnings = identify.suggest(params.paths, say)
    return {"files": details, "warnings": warnings, "parts": [
        {"name": x.name, "role": x.role, "focus": x.focus, "why": x.why, "sure": x.sure,
         "files": [{"path": str(f.path), "name": f.name, "mic": f.mic, "offset_s": f.offset_s} for f in x.files]}
        for x in parts]}


def understand(request: str, brief) -> interpret.Understanding:
    understood = interpret.interpret(request, brief) if request.strip() else interpret.Understanding(brief)
    if understood.questions:
        raise Unclear("\n".join(understood.questions))
    return understood


def create(params: Create, say) -> dict:
    if session.version_numbers(params.folder):
        raise ValueError("That folder already holds a project.")
    say("Reading your request", 0.0)
    draft = Brief(parts=[PartBrief(name=x.name, role=x.role, focus=x.focus, mics=[
        MicBrief(name=f.name, source=SourceRef(file="-", sha256="0" * 64), mic=f.mic) for f in x.files]) for x in params.parts])
    understand(params.request, draft)  # ask any question before copying anything
    say("Copying recordings", 0.01)
    parts = [identify.PartSuggestion(x.name, x.role, x.focus, "", True, [
        identify.FileSuggestion(f.path, f.name, f.mic, f.offset_s, f.clips) for f in x.files]) for x in params.parts]
    brief = session.import_parts(parts, params.folder, style=params.style, delivery=params.delivery)
    understood = understand(params.request, brief)
    return {"version": session.make_version(understood.brief, params.folder, request=params.request,
                                            changes=understood.changes, say=say)}


def check_request(params: Ask, _say) -> dict:
    understood = interpret.interpret(params.request, session.load_brief(params.folder, params.version))
    return {"changes": understood.changes, "questions": understood.questions}


def revise(params: Ask, say) -> dict:
    understood = understand(params.request, session.load_brief(params.folder, params.version))
    return {"version": session.make_version(understood.brief, params.folder, parent=params.version, request=params.request,
                                            changes=understood.changes, say=say)}


def arrangement(params: AtVersion, _say) -> dict:
    """What the timeline shows for a finished version: every recording's outline, and how the tracks are cut and placed."""
    def one(file: str) -> dict:
        audio, info = audio_io.load_audio(params.folder / "Originals" / file)
        return {"file": file, "duration_s": info.duration_s, "shape": audio_io.shape(audio, info.sample_rate)}

    def clip(c) -> dict:
        return {"at_s": c.at_s, "from_s": c.from_s, "to_s": c.to_s, "file": c.source.file if c.source else None}

    parts = session.load_brief(params.folder, params.version).parts
    return {"recordings": parallel.each(one, sorted(session.recordings(parts))), "tracks": [
        {"name": m.name, "part": x.name, "role": x.role, "file": m.source.file, "offset_s": m.offset_s,
         "clips": m.clips and [clip(c) for c in m.clips]} for x in parts for m in x.mics]}


def rearrange(params: Arrange, say) -> dict:
    brief = session.load_brief(params.folder, params.version)
    if unknown := set(params.clips) - {m.name for x in brief.parts for m in x.mics}:
        raise ValueError(f"There is no recording called {', '.join(sorted(unknown))}.")
    known = session.recordings(brief.parts)
    if missing := {c.file for clips in params.clips.values() for c in clips or [] if c.file} - set(known):
        raise ValueError(f"There is no recording called {', '.join(sorted(missing))}.")

    def placed(mic):
        clips = params.clips.get(mic.name, mic.clips)
        if mic.name not in params.clips or clips == []:
            return mic
        if clips is None:
            return mic.model_copy(update={"clips": None, "offset_s": 0.0})
        return mic.model_copy(update=session.on_one_track([(c, known[c.file] if c.file else mic.source) for c in clips], mic.source))

    moved, gone, parts = [], [], []
    for x in brief.parts:
        gone += [m.name for m in x.mics if params.clips.get(m.name) == []]
        mics = [(m, placed(m)) for m in x.mics if m.name not in gone]
        moved += [b.name for a, b in mics if a != b]
        if mics:
            parts.append(x.model_copy(update={"mics": [b for _, b in mics]}))
    if not parts:
        raise ValueError("Every track is empty, so there is nothing to mix.")
    if not moved and not gone:
        raise ValueError("Nothing was moved or cut.")
    wanted = Brief.model_validate(brief.model_copy(update={"parts": parts}).model_dump())
    changes = [f"Timeline: {what} {', '.join(names)}" for what, names in (("changed", moved), ("removed", gone)) if names]
    return {"version": session.make_version(wanted, params.folder, parent=params.version, request="", changes=changes, say=say)}


def convert(params: Convert, _say) -> dict:
    """A WAV the app can play while the song is being arranged: the recording itself, or a copy when it is in another format."""
    if audio_io.playable(params.path):
        return {"path": str(params.path)}
    if not params.to.exists():
        audio, info = audio_io.load_audio(params.path)
        audio_io.write_wav(params.to, audio, info.sample_rate, "PCM_24" if info.subtype in ("PCM_16", "PCM_24") else "FLOAT")
    return {"path": str(params.to)}


def describe(params: AtVersion, say) -> dict:
    return assist.describe(params.folder, params.version, say)


def check_proposal(params: Proposed, _say) -> dict:
    """What an AI's answer would change. Nothing is rendered."""
    brief = session.load_brief(params.folder, params.version)
    proposal = assist.read(params.proposal, brief)
    return {"changes": [] if proposal.questions else assist.changes(brief, assist.apply(proposal, brief)),
            "questions": proposal.questions, "cannot": proposal.cannot}


def revise_assisted(params: Assist, say) -> dict:
    brief = session.load_brief(params.folder, params.version)
    proposal = assist.read(params.proposal, brief)
    wanted = assist.apply(proposal, brief)
    changes = assist.changes(brief, wanted)
    if proposal.questions or not changes:
        raise assist.BadProposal("There is nothing to change.")
    return {"version": session.make_version(
        wanted, params.folder, parent=params.version, request=params.request, changes=changes, say=say,
        assisted={"provider": params.provider, "model": params.model, "proposal": proposal.model_dump(exclude_none=True)})}


def open_project(params: Folder, _say) -> dict:
    if not session.version_numbers(params.folder):
        raise ValueError("There is no finished mix in that folder.")
    return {"versions": session.versions(params.folder)}


def report(params: AtVersion, _say) -> dict:
    folder = params.folder / f"v{params.version:03d}"
    return {"changes_allowed": (folder / "brief.json").exists(), "report": json.loads((folder / "report.json").read_text("utf-8")),
            "plan": json.loads((folder / "plan.json").read_text("utf-8")), "text": (folder / "report.md").read_text("utf-8"),
            "timeline": json.loads((folder / "timeline.json").read_text("utf-8"))}


def export(params: Export, say) -> dict:
    say("Exporting", 0.5)
    return {"folder": str(session.export(params.folder, params.version, params.destination, list(params.items),
                                         bit_depth=params.bit_depth, sample_rate=params.sample_rate))}


QUICK = {"hello": (Nothing, hello), "check_request": (Ask, check_request), "check_proposal": (Proposed, check_proposal),
         "open": (Folder, open_project), "report": (AtVersion, report), "arrangement": (AtVersion, arrangement), "convert": (Convert, convert)}
JOBS = {"suggest": (Suggest, suggest), "create": (Create, create), "revise": (Ask, revise), "rearrange": (Arrange, rearrange),
        "describe": (AtVersion, describe), "revise_assisted": (Assist, revise_assisted),
        "export": (Export, export)}  # one at a time, can be cancelled


class Service:
    def __init__(self, output) -> None:
        self.output, self.lock = output, threading.Lock()
        self.quick, self.jobs = ThreadPoolExecutor(2), ThreadPoolExecutor(1)
        self.waiting: set[int] = set()
        self.running: int | None = None

    def send(self, **message) -> None:
        line = json.dumps(message, ensure_ascii=True, allow_nan=False)
        with self.lock:
            self.output.write(line + "\n")
            self.output.flush()

    def fail(self, id_, kind: str, message: str) -> None:
        self.send(id=id_, error={"kind": kind, "message": message})

    def receive(self, line: str) -> None:
        try:
            message = json.loads(line)
            id_, method = message["id"], message["method"]
            if type(id_) is not int or not isinstance(method, str):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            return self.fail(None, "invalid", "That was not a valid request.")
        if method == "cancel":
            return self.cancel(message.get("params", {}).get("id"))
        table, pool = (JOBS, self.jobs) if method in JOBS else (QUICK, self.quick)
        if method not in table:
            return self.fail(id_, "invalid", f"Unknown request '{method}'.")
        model, work = table[method]
        try:
            params = model.model_validate_json(json.dumps(message.get("params", {})))
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
            return self.fail(id_, "invalid", problems)
        if table is JOBS:
            with self.lock:
                self.waiting.add(id_)
        pool.submit(self.work, id_, work, params, table is JOBS)

    def cancel(self, target) -> None:
        with self.lock:
            self.waiting.discard(target)
            if self.running is not None and self.running == target:
                parallel.stop.set()

    def work(self, id_: int, work, params, is_job: bool) -> None:
        def say(stage: str, done: float) -> None:
            parallel.check()
            self.send(id=id_, progress={"stage": stage, "done": done})

        try:
            if is_job:
                with self.lock:
                    if id_ not in self.waiting:
                        raise parallel.Cancelled
                    self.waiting.discard(id_)
                    self.running = id_
                    parallel.stop.clear()
            self.send(id=id_, result=work(params, say))
        except parallel.Cancelled:
            self.fail(id_, "cancelled", "Stopped. Nothing was saved.")
        except Unclear as exc:
            self.fail(id_, "unclear", str(exc))
        except assist.BadProposal as exc:
            self.fail(id_, "proposal", str(exc))
        except (ValueError, OSError) as exc:
            self.fail(id_, "problem", str(exc))
        except Exception as exc:  # a bug in the engine: say so plainly, and keep the details for the log
            traceback.print_exc(file=sys.stderr)
            self.fail(id_, "bug", f"The engine hit an unexpected error ({type(exc).__name__}: {exc}).")
        finally:
            if is_job:
                with self.lock:
                    self.running = None
                    parallel.stop.clear()


def serve() -> int:
    output = sys.stdout
    sys.stdout = sys.stderr  # a stray print must never corrupt the conversation
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    service = Service(output)
    for line in sys.stdin:
        if line.strip():
            service.receive(line)
    os._exit(0)  # the app has gone. Unfinished output is cleared the next time the project is used.
