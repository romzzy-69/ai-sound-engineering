"""A loudness-matched blind A/B test that runs from a local web page."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from . import parallel
from .audio_io import write_wav
from .dsp import levels
from .dsp.chain import db_gain

FILES = {"balance": "1.wav", "mix": "2.wav", "master": "3.wav"}


def write(folder: Path, rate: int, versions: dict[str, np.ndarray]) -> None:
    """Match every version to one loudness, low enough that none of them clips."""
    loudness = dict(zip(versions, parallel.each(lambda v: levels.integrated_loudness(v, rate), versions.values())))
    if any(v is None for v in loudness.values()):
        return
    shared = min(-16.0, *(loudness[k] - levels.true_peak_db(v) - 1.0 for k, v in versions.items()))
    parallel.each(lambda key: write_wav(folder / FILES[key], versions[key] * db_gain(shared - loudness[key]), rate,
                                        "PCM_16"), versions)
    page = (Path(__file__).parent / "blindtest.html").read_text("utf-8")
    (folder / "Start blind test.html").write_text(page, "utf-8")
