"""What the user wants: the parts, the style, and every adjustment asked for so far.

Revisions change the brief, never a finished plan. The engine then plans again from the original
recordings, so processing cannot pile up from one version to the next.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, model_validator

from . import plan as p
from .plan import MicKind, Role, SourceRef, Strict


def tidy(text: object) -> object:
    """One line of plain text, cut to a sensible length. Used for words that came from an AI."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:240] if isinstance(text, str) else text


class Filter(Strict):
    """An exact filter asked for through AI-assisted mixing. Narrower limits than the engine's own."""

    op: Literal["bell", "low_shelf", "high_shelf", "high_pass", "low_pass"]
    freq_hz: float = Field(ge=30, le=16000, description="high_pass up to 250, low_pass from 4000, shelves from 40 to 14000.")
    gain_db: float = Field(default=0, ge=-6, le=4, description="Not used by high_pass and low_pass.")
    q: float = Field(default=1, ge=0.4, le=4, description="Width of a bell. Higher is narrower.")
    reason: Annotated[str, BeforeValidator(tidy)] = Field(default="", description="Why, in a few plain words.")

    @model_validator(mode="after")
    def sensible(self):
        low, high = {"high_pass": (30, 250), "low_pass": (4000, 16000), "bell": (30, 16000)}.get(self.op, (40, 14000))
        if not low <= self.freq_hz <= high:
            raise ValueError(f"{self.op} needs freq_hz from {low} to {high}")
        return self

    @property
    def words(self) -> str:
        at = f"{self.freq_hz / 1000:.1f} kHz" if self.freq_hz >= 1000 else f"{self.freq_hz:.0f} Hz"
        if self.op in ("high_pass", "low_pass"):
            return f"nothing {'below' if self.op == 'high_pass' else 'above'} {at}"
        return f"{self.gain_db:+.1f} dB {({'low_shelf': 'below', 'high_shelf': 'above'}).get(self.op, 'around')} {at}"

    def operation(self) -> p.Operation:
        reason = f"AI suggestion: {self.reason}" if self.reason else "AI suggestion."
        if self.op == "bell":
            return p.Bell(freq_hz=self.freq_hz, gain_db=self.gain_db, q=self.q, reason=reason)
        if self.op in ("low_shelf", "high_shelf"):
            return p.Shelf(op=self.op, freq_hz=self.freq_hz, gain_db=self.gain_db, reason=reason)
        return (p.HighPass if self.op == "high_pass" else p.LowPass)(freq_hz=self.freq_hz, reason=reason)


class PartAdjust(Strict):
    """User requests for one part. Zero means "the engine decides"."""

    level_db: float = Field(default=0, ge=-12, le=12)
    presence_db: float = Field(default=0, ge=-4, le=4)
    brightness_db: float = Field(default=0, ge=-5, le=5)
    warmth_db: float = Field(default=0, ge=-5, le=5)
    mud_db: float = Field(default=0, ge=-6, le=0)
    harsh_db: float = Field(default=0, ge=-6, le=0)
    control: float = Field(default=0, ge=-1, le=1)  # -1 leaves dynamics alone, +1 evens them out more
    reverb_db: float = Field(default=0, ge=-20, le=10)
    width: float = Field(default=1, ge=0, le=1.5)
    pan: float | None = Field(default=None, ge=-1, le=1)
    attack_ms: float | None = Field(default=None, ge=5, le=80)  # of the compressor


class MasterAdjust(Strict):
    loudness_db: float = Field(default=0, ge=-6, le=6)
    brightness_db: float = Field(default=0, ge=-3, le=3)
    warmth_db: float = Field(default=0, ge=-3, le=3)
    control: float = Field(default=0, ge=-1, le=1)


class MicBrief(Strict):
    name: str = Field(min_length=1, max_length=80)
    source: SourceRef
    mic: MicKind = "close"
    offset_s: float = Field(default=0, ge=0, le=3600)
    clips: p.Clips = None  # instead of the whole recording from offset_s
    flip_polarity: bool = False  # only ever set by the user


class PartBrief(Strict):
    name: str = Field(min_length=1, max_length=80)
    role: Role = "other"
    focus: bool = False  # should this part sit in front?
    mics: list[MicBrief] = Field(min_length=1, max_length=16)
    adjust: PartAdjust = PartAdjust()
    filters: list[Filter] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def boosts_are_modest(self):
        if sum(max(f.gain_db, 0) for f in self.filters) > 8:
            raise ValueError(f"{self.name}: filters may add 8 dB at most together")
        return self


class Brief(Strict):
    style: str = "neutral"
    delivery: str = "conservative"
    dry: bool = False
    reverb_db: float = Field(default=0, ge=-12, le=10)
    parts: list[PartBrief] = Field(min_length=1, max_length=64)
    master: MasterAdjust = MasterAdjust()

    @model_validator(mode="after")
    def names_are_unique(self):
        for names in ([p.name for p in self.parts], [m.name for p in self.parts for m in p.mics]):
            if len({n.casefold() for n in names}) != len(names):
                raise ValueError("part and track names must be unique")
        return self
