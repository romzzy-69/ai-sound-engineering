# Third-party licences

Packages needed to run the engine, as declared in their own metadata.

| Package | Version | Licence |
|---|---|---|
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| scipy | 1.18.1 | BSD License |
| numba | 0.68.1 | BSD License |
| llvmlite | 0.50.0 | BSD-2-Clause AND Apache-2.0 WITH LLVM-exception |
| soundfile | 0.14.0 | BSD License |
| soxr | 1.2.0 | LGPL-2.1-or-later |
| pydantic | 2.14.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| cffi | 2.1.1 | MIT-0 |
| pycparser | 3.12 | BSD-3-Clause |
| annotated-types | 0.9.0 | MIT |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |

The soundfile wheel also bundles libsndfile (LGPL-2.1-or-later).

## Desktop app

| Package | Licence |
|---|---|
| Electron | MIT. Its Chromium and FFmpeg parts have their own licences, listed in `LICENSES.chromium.html` beside the program |
| react, react-dom, scheduler | MIT |
| Barlow and Barlow Semi Condensed fonts | OFL-1.1 |
| Python | PSF-2.0 |
| PyInstaller start-up program | GPL-2.0-or-later, with an exception that allows any use |

The installer puts each package's licence text in `resources/licences`. `build/licences.py` stops the build if one is missing.

Anyone who distributes the installer must also offer the complete source code, because the project is GPL.
