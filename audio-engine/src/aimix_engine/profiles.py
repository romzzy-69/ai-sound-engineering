"""Style and delivery profiles: versioned JSON data with tendencies and limits, not fixed chains."""

from __future__ import annotations

import json
import sys
from functools import cache
from pathlib import Path

from pydantic import Field

from .plan import Role, Strict

# The packaged program carries its profiles beside its own code. From source, they sit at the top of the repository.
PROFILE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[3])) / "profiles"


class RoleTendency(Strict):
    lowest_note_hz: float = Field(ge=20, le=200)  # anything below this is rumble, not music
    high_pass_max_hz: float = Field(ge=20, le=200)
    check_mud: bool  # off for melody instruments, whose notes live where mud does
    max_peak_db: float = Field(ge=0, le=12)  # most that stray hits may be reduced
    compress_above_spread_db: float = Field(ge=2, le=30)
    max_compression_db: float = Field(ge=0, le=8)
    attack_ms: float = Field(ge=0.5, le=100)
    release_ms: float = Field(ge=20, le=1000)
    reverb_send_db: float = Field(ge=-40, le=6)
    check_harsh: bool = True  # off for drums, which are bright by nature


class Instrument(Strict):
    """What the engine knows about one kind of instrument. Anything left out comes from the one it is `like`."""

    id: Role
    label: str
    group: str
    words: str  # how file names spell it
    spoken: str  # how people ask for it
    name: str | None = None  # suggested name, when the label is not a good one
    like: Role | None = None
    focus: bool = False  # suggested for the front
    lows: bool = False  # reaches the lowest octave, so the master may bring that up
    centre: bool = False  # belongs in the middle
    first: bool = False  # "Vocals Banjo" is the banjo player's voice, not the banjo
    last: bool = False  # only when the name says nothing more exact
    same_above: float = Field(default=0.08, ge=0, le=2)  # similarity that makes two of these one instrument
    level_lu: float = Field(default=0, ge=-20, le=6)  # against an ordinary supporting part
    lowest_note_hz: float | None = None
    high_pass_max_hz: float | None = None
    check_mud: bool | None = None
    check_harsh: bool | None = None
    max_peak_db: float | None = None
    compress_above_spread_db: float | None = None
    max_compression_db: float | None = None
    attack_ms: float | None = None
    release_ms: float | None = None
    reverb_send_db: float | None = None

    @property
    def called(self) -> str:
        return self.name or self.label.title()


class StyleProfile(Strict):
    name: str
    version: int
    description: str
    roles: dict[Role, RoleTendency]
    mud_tolerance_db: float = Field(ge=0, le=12)
    harsh_tolerance_db: float = Field(ge=0, le=12)
    max_tone_cut_db: float = Field(ge=0, le=6)
    focus_lu: float = Field(ge=0, le=8)  # how far the focus sits above the backing
    presence_gap_db: float = Field(ge=0, le=12)
    max_masking_cut_db: float = Field(ge=0, le=6)
    pair_pan: float = Field(ge=0, le=1)  # one rhythm against one lead
    doubles_pan: float = Field(ge=0, le=1)  # two takes of the same part
    second_mic_db: float = Field(ge=-30, le=0)  # extra mics, relative to the main one
    far_mic_db: float = Field(ge=-30, le=0)
    di_db: float = Field(ge=-30, le=0)
    reverb_below_mix_lu: float = Field(ge=6, le=40)
    room_size: float = Field(ge=0, le=0.9)
    damping: float = Field(ge=0, le=1)
    predelay_ms: float = Field(ge=0, le=100)
    ride_amount: float = Field(default=0.4, ge=0, le=1)  # how closely a lead is held to its typical level
    max_presence_lift_db: float = Field(default=2, ge=0, le=4)
    darker_db: float = Field(default=0, ge=-6, le=8)  # how much softer the top end usually is than on most records

    def tendency(self, role: Role) -> RoleTendency:
        """The style's own values for the closest instrument it describes, with this instrument's own on top."""
        if role in self.roles:
            return self.roles[role]
        about = instruments()[role]
        own = {k: v for k in RoleTendency.model_fields if (v := getattr(about, k)) is not None}
        return RoleTendency.model_validate({**self.tendency(about.like).model_dump(), **own})


class DeliveryProfile(Strict):
    name: str
    version: int
    description: str
    target_lufs: float = Field(ge=-30, le=-6)
    ceiling_dbtp: float = Field(ge=-6, le=-0.1)
    max_limiting_db: float = Field(ge=0, le=12)
    limiter_release_ms: float = Field(ge=20, le=1000)
    glue_above_spread_db: float = Field(ge=2, le=30)
    max_glue_db: float = Field(ge=0, le=4)
    max_peak_db: float = Field(default=0, ge=0, le=6)  # most the sharpest hits are caught before the limiter
    max_tone_db: float = Field(default=3, ge=0, le=5)  # most any one filter moves the overall tone


@cache
def instruments() -> dict[Role, Instrument]:
    """Every instrument, in the order the app lists them."""
    found = [Instrument.model_validate(x) for x in json.loads((PROFILE_DIR / "instruments.json").read_text("utf-8"))]
    return {x.id: x for x in found}


def available(kind: str) -> list[str]:
    return sorted(f.stem for f in (PROFILE_DIR / kind).glob("*.json"))


def _load(kind: str, name: str, model):
    if name not in available(kind):
        raise ValueError(f"Unknown profile '{name}'. Available: {', '.join(available(kind))}")
    return model.model_validate(json.loads((PROFILE_DIR / kind / f"{name}.json").read_text("utf-8")))


def load_style(name: str) -> StyleProfile:
    return _load("genres", name, StyleProfile)


def load_delivery(name: str) -> DeliveryProfile:
    return _load("delivery", name, DeliveryProfile)
