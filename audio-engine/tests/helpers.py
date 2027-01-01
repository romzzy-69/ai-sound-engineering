import numpy as np
import soundfile as sf

from aimix_engine import session
from aimix_engine.analysis import analyse
from aimix_engine.brief import Brief, PartBrief
from aimix_engine.identify import FileSuggestion, PartSuggestion
from aimix_engine.mixing import planner, render
from aimix_engine.profiles import load_style

RATE = 48000
FOCUS = ("lead_guitar", "saxophone", "vocals")


def part(name, role, *files, focus=None):
    """files: paths, or (path, mic, offset) tuples"""
    files = [f if isinstance(f, tuple) else (f, "close", 0.0) for f in files]
    return PartSuggestion(name, role, role in FOCUS if focus is None else focus, "", True,
                          [FileSuggestion(p, p.stem, mic, offset) for p, mic, offset in files])


def pair(folder):
    return [part("Rhythm Guitar", "rhythm_guitar", folder / "rhythm.wav"), part("Lead Guitar", "lead_guitar", folder / "lead.wav")]


def create(parts, folder, **choices):
    number = session.make_version(session.import_parts(parts, folder, **choices), folder)
    return folder / f"v{number:03d}"


def save(folder, **tracks):
    folder.mkdir(exist_ok=True)
    for name, (audio, rate) in tracks.items():
        sf.write(folder / f"{name}.wav", audio, rate, subtype="PCM_24")
    return folder


def read(path):
    return sf.read(path, always_2d=True)[0]


def plan_in_memory(*parts, style="rock", rate=RATE, **choices):
    """parts: (name, role, [(mic kind, audio), ...], adjust dict). Returns the plan, notes and render."""
    brief = Brief(style=style, parts=[PartBrief(
        name=name, role=role, focus=role in FOCUS, adjust=adjust,
        mics=[{"name": f"{name} {i}", "mic": mic, "source": {"file": "x.wav", "sha256": "0" * 64}}
              for i, (mic, _) in enumerate(mics)]) for name, role, mics, adjust in parts], **choices)
    recordings = [[planner.Recording(a, analyse(a, rate)) for _, a in mics] for _, _, mics, _ in parts]
    plan, notes = planner.plan_mix(brief, recordings, rate, load_style(style))
    out = render.render_mix(plan, [r.audio for group in recordings for r in group])
    assert np.array_equal(out.mix, notes.render.mix)  # what planning hands on is exactly what the plan makes
    return plan, notes, out
