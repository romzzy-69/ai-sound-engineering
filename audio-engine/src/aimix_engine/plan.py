"""The processing plan: the only way anything can ask the engine to change audio.

Every operation is on a fixed list and every parameter has hard limits. Unknown operations,
unknown fields and out-of-range values are rejected before any audio is touched.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal, Union

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 2

# Described in profiles/instruments.json.
Role = Literal[
    "rhythm_guitar", "lead_guitar", "acoustic_guitar", "bass", "banjo", "mandolin", "ukulele", "vocals",
    "backing_vocals", "kick", "snare", "toms", "hi_hat", "cymbals", "drum_kit", "percussion", "piano",
    "keyboard", "organ", "accordion", "violin", "cello", "double_bass", "strings", "harp", "saxophone",
    "trumpet", "trombone", "brass", "flute", "clarinet", "harmonica", "room", "other",
]
MicKind = Literal["close", "far", "di"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


class HighPass(Strict):
    op: Literal["high_pass"] = "high_pass"
    freq_hz: float = Field(ge=15, le=400)
    slope_db_per_octave: Literal[12, 24] = 12
    reason: str


class LowPass(Strict):
    op: Literal["low_pass"] = "low_pass"
    freq_hz: float = Field(ge=2000, le=20000)
    slope_db_per_octave: Literal[12, 24] = 12
    reason: str


class Bell(Strict):
    op: Literal["bell"] = "bell"
    freq_hz: float = Field(ge=30, le=16000)
    gain_db: float = Field(ge=-9, le=6)
    q: float = Field(ge=0.3, le=8)
    reason: str


class Shelf(Strict):
    op: Literal["low_shelf", "high_shelf"]
    freq_hz: float = Field(ge=40, le=14000)
    gain_db: float = Field(ge=-6, le=6)
    reason: str


class Compressor(Strict):
    op: Literal["compressor"] = "compressor"
    threshold_db: float = Field(ge=-60, le=0)
    ratio: float = Field(ge=1, le=6)
    knee_db: float = Field(ge=0, le=12)
    attack_ms: float = Field(ge=0.5, le=100)
    release_ms: float = Field(ge=20, le=1000)
    makeup_db: float = Field(default=0, ge=0, le=9)
    sidechain_hpf_hz: float | None = Field(default=None, ge=20, le=400)
    reason: str


class Gaps(Strict):
    """Turns a microphone down between phrases, the way an engineer automates it. Never silent, and never cut."""

    op: Literal["gaps"] = "gaps"
    playing_s: list[tuple[float, float]] = Field(min_length=1, max_length=5000)  # left alone, in order, in seconds
    reduce_db: float = Field(ge=0, le=18)
    reason: str

    @field_validator("playing_s")
    @classmethod
    def in_order(cls, value):
        times = [t for span in value for t in span]
        if times[0] < 0 or times != sorted(times):
            raise ValueError("must be in order and not overlap")
        return value


class Ride(Strict):
    """Slow fader moves that bring quiet phrases up and loud ones down. Far too slow to change a note's shape."""

    op: Literal["ride"] = "ride"
    level_db: float = Field(ge=-80, le=0)  # the level it steers towards
    floor_db: float = Field(ge=-120, le=0)  # anything quieter is not playing, so the fader holds still
    amount: float = Field(ge=0, le=1)
    range_db: float = Field(ge=0, le=6)
    reason: str


class DeEsser(Strict):
    """Turns down only the top end, and only while it jumps out, as in a sharp "s"."""

    op: Literal["de_esser"] = "de_esser"
    freq_hz: float = Field(ge=3000, le=10000)
    threshold_db: float = Field(ge=-80, le=0)
    max_db: float = Field(ge=0, le=9)
    reason: str


Operation = Annotated[Union[HighPass, LowPass, Bell, Shelf, Compressor, Gaps, Ride, DeEsser], Field(discriminator="op")]


class SourceRef(Strict):
    file: str  # relative to the session's Originals folder
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("file")
    @classmethod
    def plain_file_name(cls, value: str) -> str:
        if value in ("", ".", "..") or re.search(r'[<>:"/\\|?*\x00-\x1f]', value):
            raise ValueError("must be a plain file name")
        return value


class Stretch(Strict):
    """A stretch of a recording, and where it plays in the song. The recording itself is never changed."""

    at_s: float = Field(ge=0, le=3600)
    from_s: float = Field(ge=0, le=36000)
    to_s: float = Field(gt=0, le=36000)

    @model_validator(mode="after")
    def long_enough(self):
        if self.to_s - self.from_s < 0.01:
            raise ValueError("a clip must last at least a hundredth of a second")
        return self


class Clip(Stretch):
    source: SourceRef | None = None  # another recording on the same track. None is the track's own.


def in_order(clips: list[Stretch] | None) -> list[Stretch] | None:
    for a, b in zip(clips or [], (clips or [])[1:]):
        if b.at_s < a.at_s + a.to_s - a.from_s - 0.001:
            raise ValueError("clips must be in order and not overlap")
    return clips


Clips = Annotated[list[Clip] | None, Field(min_length=1, max_length=500), AfterValidator(in_order)]


class MicPlan(Strict):
    """One recording. Most parts have one; some instruments are recorded with several mics."""

    name: str = Field(min_length=1, max_length=80)
    source: SourceRef
    offset_s: float = Field(default=0, ge=0, le=3600)
    clips: Clips = None  # cut up and placed while the recording is read, so the rest of the engine sees the result
    gain_db: float = Field(default=0, ge=-60, le=40)
    flip_polarity: bool = False
    operations: list[Operation] = Field(default_factory=list, max_length=4)


class PartPlan(Strict):
    """One instrument. Its operations act on all of its mics together, which protects their phase."""

    name: str = Field(min_length=1, max_length=80)
    role: Role
    mics: list[MicPlan] = Field(min_length=1, max_length=16)
    operations: list[Operation] = Field(default_factory=list, max_length=16)
    fader_db: float = Field(default=0, ge=-60, le=24)
    pan: float = Field(default=0, ge=-1, le=1)
    width: float = Field(default=1, ge=0, le=1.5)
    reverb_send_db: float | None = Field(default=None, ge=-40, le=12)


class ReverbPlan(Strict):
    room_size: float = Field(ge=0, le=0.9)
    damping: float = Field(ge=0, le=1)
    predelay_ms: float = Field(ge=0, le=100)
    low_cut_hz: float = Field(ge=100, le=800)
    high_cut_hz: float = Field(ge=2000, le=14000)
    return_db: float = Field(ge=-60, le=30)
    reason: str


class MixPlan(Strict):
    sample_rate: int = Field(ge=32000, le=192000)
    tail_s: float = Field(ge=0, le=10)
    parts: list[PartPlan] = Field(min_length=1, max_length=64)
    reverb: ReverbPlan | None = None
    # One gain shared by every part and effect return, so exported files still add up to the mix.
    session_trim_db: float = Field(default=0, ge=-60, le=40)

    @property
    def mics(self) -> list[MicPlan]:
        return [mic for part in self.parts for mic in part.mics]

    @model_validator(mode="after")
    def names_are_unique(self):
        for names in ([p.name for p in self.parts], [m.name for m in self.mics]):
            if len({n.casefold() for n in names}) != len(names):
                raise ValueError("part and track names must be unique")
        return self


class MasterPlan(Strict):
    operations: list[Operation] = Field(default_factory=list, max_length=8)
    gain_db: float = Field(ge=-30, le=40)
    ceiling_dbtp: float = Field(ge=-6, le=-0.1)
    limiter_release_ms: float = Field(ge=20, le=1000)
    target_lufs: float = Field(ge=-30, le=-6)
    reason: str


class SessionPlan(Strict):
    schema_version: Literal[2] = SCHEMA_VERSION
    engine_version: str
    style: str
    delivery: str
    mix: MixPlan
    master: MasterPlan
