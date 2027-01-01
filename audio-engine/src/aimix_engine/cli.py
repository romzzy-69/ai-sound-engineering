"""Command line for the engine: inspect, mix, revise, render, serve."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import get_args

from pydantic import ValidationError

from . import __version__, identify, interpret, profiles, session
from .plan import Role

AUDIO = {".wav", ".flac", ".aif", ".aiff"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aimix", description="Mix and master recorded music locally.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    inspect = commands.add_parser("inspect", help="measure recordings and suggest what they are, changing nothing")
    mix = commands.add_parser("mix", help="start a session: mix and master a set of recordings")
    for command in (inspect, mix):
        command.add_argument("files", type=Path, nargs="+", help="recordings, or a folder of them")
    mix.add_argument("--out", type=Path, required=True, metavar="FOLDER", help="session folder")
    mix.add_argument("--style", default="neutral", choices=profiles.available("genres"))
    mix.add_argument("--master", default="conservative", choices=profiles.available("delivery"))
    mix.add_argument("--role", action="append", default=[], metavar="PART=ROLE",
                     help=f"correct a suggestion, for example \"Guitar=lead_guitar\". Roles: {', '.join(get_args(Role))}")
    mix.add_argument("--focus", action="append", metavar="PART", help="part that should sit in front (repeat for more)")
    mix.add_argument("--dry", action="store_true", help="no added reverb")

    revise = commands.add_parser("revise", help='ask for a change, for example "sax a little louder, less reverb"')
    revise.add_argument("session", type=Path)
    revise.add_argument("request")
    revise.add_argument("--from", dest="start", type=int, metavar="N", help="version to change (default: the latest)")

    render = commands.add_parser("render", help="render a saved plan.json again")
    render.add_argument("plan", type=Path)
    for command in (mix, revise, render):
        command.add_argument("--bits", default="24", choices=list(session.SUBTYPES))

    commands.add_parser("serve", help="talk to the desktop app over standard input and output")
    return parser


def find_files(paths: list[Path]) -> list[Path]:
    files = []
    for path in paths:
        files += sorted(f for f in path.iterdir() if f.suffix.lower() in AUDIO) if path.is_dir() else [path]
    if not files:
        raise ValueError("No WAV, FLAC or AIFF recordings found there.")
    return files


def show(parts: list[identify.PartSuggestion]) -> None:
    for part in parts:
        print(f"{part.name}: {part.role}{', in front' if part.focus else ''} ({part.why})")
        for file in part.files:
            print(f"    {file.path.name} ({file.mic})")


def correct(parts: list[identify.PartSuggestion], roles: list[str], focus: list[str] | None) -> None:
    by_name = {part.name.casefold(): part for part in parts}

    def find(name: str) -> identify.PartSuggestion:
        if name.strip().casefold() not in by_name:
            raise ValueError(f"There is no part called '{name.strip()}'. Parts: {', '.join(x.name for x in parts)}")
        return by_name[name.strip().casefold()]

    for item in roles:
        name, _, role = item.rpartition("=")
        if role not in get_args(Role):
            raise ValueError(f"'{role}' is not a role. Roles: {', '.join(get_args(Role))}")
        part = find(name)
        part.role, part.focus = role, profiles.instruments()[role].focus
    if focus:
        chosen = [find(name) for name in focus]
        for part in parts:
            part.focus = part in chosen


def run(args) -> None:
    started = time.perf_counter()

    def say(stage: str, _done: float = 0) -> None:
        print(f"[{time.perf_counter() - started:5.1f}s] {stage}", flush=True)

    if args.command == "inspect":
        parts, details, warnings = identify.suggest(find_files(args.files))
        show(parts)
        for d in details:
            loudness = d["analysis"]["loudness_lufs"]
            print(f"{d['name']}: {d['duration_s']:.1f} s, {d['sample_rate']} Hz, {d['channels']} ch, {d['format']}, "
                  f"{'silent' if loudness is None else f'{loudness:.1f} LUFS'}, peak {d['analysis']['sample_peak_db']:.1f} dBFS")
        for warning in warnings:
            print(f"! {warning}")
        return
    if args.command == "mix":
        folder = args.out
        if session.version_numbers(folder):
            raise ValueError(f"{folder} already holds a session. Use 'revise', or choose a new folder.")
        say("Working out what the recordings are")
        parts, _, _ = identify.suggest(find_files(args.files))
        correct(parts, args.role, args.focus)
        show(parts)
        brief = session.import_parts(parts, folder, style=args.style, delivery=args.master, dry=args.dry)
        number = session.make_version(brief, folder, bit_depth=args.bits, say=say)
    elif args.command == "revise":
        folder = args.session
        numbers = session.version_numbers(folder)
        if not numbers:
            raise ValueError(f"{folder} has no versions yet. Start with 'mix'.")
        start = args.start or numbers[-1]
        if start not in numbers:
            raise ValueError(f"There is no version {start}. Versions: {', '.join(map(str, numbers))}")
        understood = interpret.interpret(args.request, session.load_brief(folder, start))
        for change in understood.changes:
            print(f"- {change}")
        if understood.questions:
            raise ValueError("Nothing was rendered, because something was unclear.\n" + "\n".join(understood.questions))
        number = session.make_version(understood.brief, folder, parent=start, request=args.request,
                                      changes=understood.changes, bit_depth=args.bits, say=say)
    else:
        folder = args.plan.resolve().parents[1]
        number = session.render_plan(args.plan, folder, bit_depth=args.bits, say=say)
    result = folder / f"v{number:03d}"
    print(f"\n{(result / 'report.md').read_text('utf-8')}\nFiles are in: {result.resolve()}")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args()
    if args.command == "serve":
        from .service import serve

        return serve()
    try:
        run(args)
    except ValidationError as exc:
        problems = "\n".join(f"  {'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        print(f"Error: the settings were rejected.\n{problems}", file=sys.stderr)
        return 2
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelled. Unfinished output was removed.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
