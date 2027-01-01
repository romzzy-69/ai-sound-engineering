"""Renders a mix plan: mics, parts, shared reverb, then the stereo sum."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from .. import parallel
from ..dsp import chain, filters, spatial
from ..dsp.chain import db_gain
from ..plan import MicPlan, MixPlan, PartPlan, ReverbPlan


@dataclass
class MixRender:
    tracks: list[np.ndarray]  # one per recording, processed, without shared reverb
    reverb_return: np.ndarray | None
    mix: np.ndarray  # exactly the sum of everything above

    def at(self, gain_db: float) -> MixRender:
        """Changes every level together, as if the plan had asked for it. Uses this render up, to save memory."""
        for x in [*self.tracks, *([] if self.reverb_return is None else [self.reverb_return])]:
            x *= db_gain(gain_db)
        self.mix = self.tracks[0].copy()
        for x in self.tracks[1:]:
            self.mix += x
        if self.reverb_return is not None:
            self.mix += self.reverb_return
        return self


def session_length(sources: list[np.ndarray], offsets_s: list[float], rate: int, tail_s: float) -> int:
    ends = [int(round(o * rate)) + s.shape[0] for s, o in zip(sources, offsets_s, strict=True)]
    return max(ends) + int(round(tail_s * rate))


def on_timeline(audio: np.ndarray, offset_s: float, rate: int, length: int) -> np.ndarray:
    """Pad to the shared session length. Never trims or moves the recording."""
    start = int(round(offset_s * rate))
    out = np.zeros((length, audio.shape[1]))
    out[start : start + audio.shape[0]] = audio
    return out


def render_mic(source: np.ndarray, mic: MicPlan, rate: int, length: int) -> np.ndarray:
    """A mono recording stays one column, standing for two identical sides, until it is placed. Half the work."""
    gain = db_gain(mic.gain_db) * (-1 if mic.flip_polarity else 1) * (np.sqrt(0.5) if source.shape[1] == 1 else 1)
    return chain.run(on_timeline(source, mic.offset_s, rate, length) * gain, rate, mic.operations)


def render_part(mics: list[np.ndarray], part: PartPlan, rate: int) -> list[np.ndarray]:
    mics = chain.run_together(spatial.matched(mics), rate, part.operations)
    return [spatial.place(m, part.pan, part.width) * db_gain(part.fader_db) for m in mics]


def render_reverb(parts: Iterable[np.ndarray], plans: list[PartPlan], settings: ReverbPlan, rate: int) -> np.ndarray:
    send = 0.0
    for audio, part in zip(parts, plans, strict=True):
        send = send if np.ndim(send) else np.zeros_like(audio)
        if part.reverb_send_db is not None:
            send += audio * db_gain(part.reverb_send_db)
    send = filters.apply(send, filters.high_pass(rate, settings.low_cut_hz, 12))
    send = filters.apply(send, filters.low_pass(rate, settings.high_cut_hz, 12))
    wet = spatial.reverb(send, rate, settings.room_size, settings.damping, settings.predelay_ms)
    return wet * db_gain(settings.return_db)


def render_mix(plan: MixPlan, sources: list[np.ndarray]) -> MixRender:
    """`sources` holds one recording per mic, in plan order."""
    rate = plan.sample_rate
    length = session_length(sources, [m.offset_s for m in plan.mics], rate, plan.tail_s)
    remaining = iter(sources)
    jobs = [(part, [next(remaining) for _ in part.mics]) for part in plan.parts]
    rendered = parallel.each(
        lambda job: render_part([render_mic(s, m, rate, length) for s, m in zip(job[1], job[0].mics, strict=True)],
                                job[0], rate), jobs)
    wet = render_reverb((np.sum(mics, axis=0) for mics in rendered), plan.parts, plan.reverb, rate) if plan.reverb else None
    return MixRender([mic for mics in rendered for mic in mics], wet, np.empty(0)).at(plan.session_trim_db)
