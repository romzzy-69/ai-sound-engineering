"""Collects the licence text of everything shipped in the installer. Fails if one is missing."""

import shutil
import sys
from importlib.metadata import distribution
from pathlib import Path

SHIPPED = ["numpy", "scipy", "numba", "llvmlite", "soundfile", "soxr", "pydantic", "pydantic_core", "cffi",
           "pycparser", "annotated-types", "typing-inspection", "typing_extensions", "pyinstaller"]
WEB = ["react", "react-dom", "scheduler", "@fontsource/barlow", "@fontsource/barlow-semi-condensed"]
NAMES = ("licen", "copying", "notice", "authors")

out = Path(sys.argv[1])
if out.exists():
    shutil.rmtree(out)  # only ever this script's own output
missing = []


def save(name: str, files: list[Path]) -> None:
    folder = out / name.replace("/", " ").strip("@")
    for number, file in enumerate(files):
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, folder / (file.name if number == 0 else f"{number} {file.name}"))
    if not files:
        missing.append(name)


for name in SHIPPED:
    found = [Path(str(f.locate())) for f in distribution(name).files or [] if f.name.lower().startswith(NAMES) and ".dist-info" in str(f)]
    save(name, [f for f in found if f.is_file()])
modules = Path(__file__).parents[1] / "node_modules"
for name in WEB:
    save(name, [f for f in (modules / name).iterdir() if f.name.lower().startswith(NAMES)])
save("python", [Path(sys.base_prefix) / "LICENSE.txt"])
print(f"Licences collected for {len(list(out.iterdir()))} packages. Without a licence file: {', '.join(missing) or 'none'}")
sys.exit(1 if missing else 0)
