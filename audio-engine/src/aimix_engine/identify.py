"""Suggests what each file is, from its name and from how the recordings relate.

These are suggestions for the user to correct, never facts.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

from . import audio_io, parallel
from .analysis import analyse, noise_warnings, track_warnings
from .mics import SAME_PERFORMANCE, Fingerprint, compare
from .plan import MicKind, Role, Stretch
from .profiles import instruments

MIC_WORDS: list[tuple[str, MicKind]] = [
    (r"far|distant|room|rooms|amb|ambient|ambience", "far"), (r"di|direct|line|piezo|pickup", "di"),
    (r"close|spot|near", "close"),
]
NOISE = r"\b(mics?|mic|microphones?|close|spot|near|far|distant|rooms?|amb|ambient|ambience|di|direct|piezo|\d+|l|r)\b"
SIDE = r"\b(l|r|left|right)\b"
READING = 0.9  # share of the work that is reading, for the progress bar


@dataclass
class FileSuggestion:
    path: Path
    name: str
    mic: MicKind
    offset_s: float = 0.0
    clips: list[Stretch] | None = None  # each may have a `path`, when it comes from another recording


@dataclass
class PartSuggestion:
    name: str
    role: Role
    focus: bool
    why: str
    sure: bool
    files: list[FileSuggestion] = field(default_factory=list)


def words(path: Path) -> str:
    """'04_AcousticGtrCloseMics' -> 'Acoustic Gtr Close Mics'"""
    text = re.sub(r"^\d+[\s_.-]+", "", path.stem)
    text = re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=\d)(?=[A-Za-z])|[_\-.]+", " ", text)
    return " ".join(text.split()) or path.stem


def _side(text: str) -> str:
    """"L" or "R" when the name says which side it is."""
    found = re.findall(SIDE, text.lower())
    return found[-1][0].upper() if found else ""


def _named(text: str) -> tuple[Role, str, bool]:
    """What the name says it is, what to call it, and whether the name was clear."""
    spoken = re.sub(r"(?<=[a-z])(?=\d)", " ", text.lower())
    found = {x.id: max((m.group() for m in re.finditer(rf"\b(?:{x.words})\b", spoken)), key=len, default="")
             for x in instruments().values()}
    fits = sorted((x for x in instruments().values() if found[x.id]),
                  key=lambda x: (x.first, not x.last, len(found[x.id])), reverse=True)
    plain = " ".join(re.sub(NOISE, "", text, flags=re.IGNORECASE).split())
    side = f" {_side(text)}" if _side(text) else ""
    if not fits:
        return "other", (plain or text) + (side if plain else ""), False
    best = fits[0]
    label = best.called
    if best.id == "rhythm_guitar" and not found[best.id].startswith("rh") and not found[best.id].startswith("rtm"):
        return best.id, f"Guitar{side}", False
    if best.same_above > 1 and plain:  # toms and shakers come in several kinds, and the file name says which
        label = plain
    elif best.first:  # whose voice it is
        player = next((x for x in fits[1:] if not x.first and not x.last), None)
        label += f" {player.called}" if player else ""
    return best.id, label + side, True


def _one_instrument(a: tuple[Role, str], b: tuple[Role, str], relation: Callable) -> bool:
    """Whether two recordings are mics on one instrument. a and b are (role, side) from their names.

    When musicians play in one room, every mic hears everyone. So names that disagree keep recordings
    apart, and names that agree need less proof.
    """
    if a[1] and b[1] and a[1] != b[1]:  # left and right belong on their own sides
        return False
    if a[0] == b[0] != "other":
        limit = instruments()[a[0]].same_above
    elif "other" in (a[0], b[0]):
        limit = SAME_PERFORMANCE
    else:
        return False
    return limit <= 1 and relation().above(limit)


def unique(name: str, taken: set[str]) -> str:
    candidate, n = name[:76], 2
    while candidate.casefold() in taken:
        candidate, n = f"{name[:72]} {n}", n + 1
    taken.add(candidate.casefold())
    return candidate


def _read(path: Path) -> tuple:
    parallel.check()
    sound, info = audio_io.load_audio(path)
    parallel.check()
    return info, analyse(sound, info.sample_rate), Fingerprint(sound, info.sample_rate), audio_io.shape(sound, info.sample_rate)


LONGEST_SONG_S = 1800


def places(stamps: list[tuple[str, float] | None], lengths: list[float]) -> list[float]:
    """Where each recording starts in the song, from what the user's DAW stored in the files.

    Only positions from one program can be compared, so that is the one that wrote most of the music.
    All zero when the files say nothing, or nothing believable.
    """
    nowhere = [0.0] * len(stamps)
    written: dict[str, float] = {}
    for stamp, length in zip(stamps, lengths, strict=True):
        if stamp:
            written[stamp[0]] = written.get(stamp[0], 0) + length
    if not written:
        return nowhere
    program = max(written, key=written.get)
    known = [s[1] if s and s[0] == program else None for s in stamps]
    first = min(at for at in known if at is not None)
    starts = [0.0 if at is None else round(at - first, 5) for at in known]
    return starts if max(starts) <= LONGEST_SONG_S else nowhere


def suggest(paths: list[Path], say: Callable[[str, float], None] = lambda stage, done: None
            ) -> tuple[list[PartSuggestion], list[dict], list[str]]:
    """Returns suggested parts, technical details per file, and warnings."""
    total = len(paths)
    say(f"Reading your recordings (0 of {total} done)", 0.0)
    with ThreadPoolExecutor(parallel.WORKERS) as pool:
        jobs = [pool.submit(_read, path) for path in paths]
        try:
            for done, job in enumerate(as_completed(jobs), 1):
                job.result()
                say(f"Reading your recordings ({done} of {total} done)", READING * done / total)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    parts: list[PartSuggestion] = []
    first: dict[int, tuple[tuple[Role, str], Fingerprint]] = {}
    details, warnings, heard_as = [], [], []
    file_names, part_names = set(), set()
    starts = places([audio_io.daw_position(path) for path in paths], [job.result()[0].duration_s for job in jobs])
    for i, (path, job) in enumerate(zip(paths, jobs, strict=True)):
        say("Matching microphones to instruments", READING + (1 - READING) * i / total)
        info, measured, heard, outline = job.result()
        text = words(path)
        name = unique(text, file_names)
        warnings += track_warnings(name, measured, info.subtype)
        heard_as.append((name, measured))
        details.append({"path": str(path), "name": name, "sample_rate": info.sample_rate, "channels": info.channels,
                        "format": info.subtype, "duration_s": round(info.duration_s, 6), "analysis": measured.to_dict(), "shape": outline})
        mic = next((kind for pattern, kind in MIC_WORDS if re.search(rf"\b(?:{pattern})\b", text.lower())), "close")
        role, label, sure = _named(text)
        said = (role, _side(text))
        home, why = None, "from the file name" if role != "other" else "the name did not match a known instrument"
        for part in parts:
            known, other = first[id(part)]
            if _one_instrument(known, said, lambda other=other: compare(other, heard)):
                home = part
                break
        if home is None:
            home = PartSuggestion(unique(label, part_names), role, instruments()[role].focus, why, sure)
            parts.append(home)
            first[id(home)] = said, heard
        elif len(home.files) == 1:
            home.why += ", and these recordings are the same performance"
        home.files.append(FileSuggestion(path, name, mic, starts[i]))
    for part in parts:  # a part needs a main mic even when its only file has an unusual name
        if part.role != "room" and all(f.mic == "far" for f in part.files):
            part.files[0].mic = "close"
    say("Matching microphones to instruments", 1.0)
    return parts, details, warnings + noise_warnings(heard_as)
