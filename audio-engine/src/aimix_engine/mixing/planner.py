"""Decides how to mix the instruments that are really there.

Order: blend each instrument's mics, clean it up, balance by loudness, open space for whatever is
in focus, place in stereo, add a shared room, then set headroom. Each step is measured, and
"do nothing" is always allowed. User requests from the brief are applied on top, within limits.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from .. import mics as mic_tools
from .. import parallel
from .. import plan as p
from .. import profiles
from ..analysis import TrackAnalysis, active_mask, band_excess, frame_rms_db, lowest_note_hz, third_octave_db
from ..brief import Brief, PartAdjust, PartBrief
from ..dsp import chain, filters, levels, spatial
from ..dsp.chain import db_gain
from ..profiles import StyleProfile
from . import phrases, render
from .decisions import fit_compressor, fit_de_esser, fit_ride, tame_peaks, tone_cut

WORKING_LUFS = -20.0
MIX_PEAK_DBTP = -6.0
TRACK_PEAK_DBTP = -1.0
PRESENCE_HZ = (1500.0, 4000.0)
MUD_HZ, HARSH_HZ = (180, 450), (2500, 5500)
MAX_UPPER_MID_CUT_DB = 4.0  # automatic cuts together, so a part is never hollowed out
TAIL_S = 3.0
PAIR_PAN = 0.8
REST_DB = 12.0  # how far a voice's microphone goes down while its singer rests
HARMONY_LU = -2.5  # a voice that mostly sings along with a busier one


@dataclass
class Recording:
    audio: np.ndarray
    analysis: TrackAnalysis

    @property
    def audible(self) -> bool:
        return self.analysis.loudness_lufs is not None

    @property
    def mono_like(self) -> bool:
        return self.audio.shape[1] == 1 or self.analysis.dual_mono


@dataclass
class Notes:
    decisions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    render: render.MixRender | None = None  # what the finished plan sounds like, so nobody has to render it again


@dataclass
class Part:
    """Working state for one instrument while it is being planned."""

    brief: PartBrief
    mics: list[p.MicPlan]
    sounds: list[np.ndarray]  # each mic after its own gain and filters
    audible: bool
    mono_like: bool
    operations: list = field(default_factory=list)
    sings: list[tuple[float, float]] | None = None  # when this voice is heard, if that is clear
    pan: float = 0.0
    fader: float = 0.0
    audio: np.ndarray | None = None  # the instrument after its operations and position, before its fader
    _done: list | None = None  # the operations already in _clean
    _clean: np.ndarray | None = None

    def refresh(self, rate: int) -> None:
        if self._done is not None and self.operations[:-1] == self._done:  # one filter more, which can follow the sum
            self._clean = chain.run(self._clean, rate, self.operations[-1:])
        elif self._done != self.operations:
            self._clean = np.sum(chain.run_together(self.sounds, rate, self.operations), axis=0)
        self._done = list(self.operations)
        self.audio = spatial.place(self._clean, self.pan, self.brief.adjust.width)

    @property
    def level(self) -> np.ndarray:
        return self.audio * db_gain(self.fader)


def blend_mics(brief: PartBrief, recordings: list[Recording], rate: int, length: int, style: StyleProfile,
               notes: Notes) -> Part:
    """One mic leads. The others support it at a level where they add something without cancelling it."""
    order = {"close": 0, "di": 1, "far": 2}
    audible = [i for i, r in enumerate(recordings) if r.audible]
    lead = min(audible, key=lambda i: (order[brief.mics[i].mic], i)) if audible else 0
    plans, sounds = [], []
    for i, (mic, recording) in enumerate(zip(brief.mics, recordings, strict=True)):
        gain, operations = 0.0, []
        if recording.audible:
            gain = WORKING_LUFS - recording.analysis.loudness_lufs
            if i != lead:
                gain += {"far": style.far_mic_db, "di": style.di_db, "close": style.second_mic_db}[mic.mic]
                if mic.mic == "far":
                    operations = [p.HighPass(freq_hz=200, reason="A distant mic adds air and room. The low end comes "
                                                                 "from the closer mic, so the two cannot cancel there.")]
        plans.append(p.MicPlan(name=mic.name, source=mic.source, offset_s=mic.offset_s, clips=mic.clips, flip_polarity=mic.flip_polarity,
                               gain_db=round(float(np.clip(gain, -60, 40)), 2), operations=operations))
        sounds.append(render.render_mic(recording.audio, plans[i], rate, length))

    for i in audible:
        if i == lead:
            continue
        before = plans[i].gain_db
        for _ in range(3):
            effect = mic_tools.interaction_db(sounds[lead], sounds[i], rate)
            worst = min(effect, key=effect.get)
            if effect[worst] > -1.0:
                break
            plans[i] = plans[i].model_copy(update={"gain_db": round(plans[i].gain_db - 3, 2)})
            sounds[i] = sounds[i] * db_gain(-3)
        if plans[i].gain_db < before:
            notes.decisions.append(f"{brief.name}: lowered {brief.mics[i].name} by {before - plans[i].gain_db:.0f} dB, "
                                   f"because it was cancelling part of the {worst} of {brief.mics[lead].name}.")
            flipped = mic_tools.interaction_db(sounds[lead], -sounds[i], rate)
            if min(flipped.values()) > 0.2:
                notes.warnings.append(f"{brief.name}: {brief.mics[i].name} may have inverted polarity. Nothing was "
                                      f'changed. To try it, ask to "flip {brief.mics[i].name}" and compare.')
    if len(audible) > 1:
        notes.decisions.append(f"{brief.name}: built the sound around {brief.mics[lead].name}, with the other "
                               f"{len(audible) - 1} underneath for support.")
    return Part(brief, plans, spatial.matched(sounds), bool(audible), all(recordings[i].mono_like for i in audible))


def find_phrases(parts: list[Part], rate: int, notes: Notes) -> None:
    """Work out when each singer sings. Instruments are left alone: their microphones carry the sound of the band."""
    voices = [x for x in parts if profiles.instruments()[x.brief.role].group == "Vocals"]
    if not voices:
        return
    power = parallel.each(lambda x: phrases.voice_power(np.sum(x.sounds, axis=0), rate), parts)
    for x in voices:
        at = parts.index(x)
        x.sings = phrases.singing(power[at], np.column_stack([np.empty((power[at].size, 0)), *power[:at], *power[at + 1:]]))
    if quiet := [x.brief.name for x in voices if x.sings]:
        notes.decisions.append(f"Turned the microphone{'s' if len(quiet) > 1 else ''} of {' and '.join(quiet)} down between phrases.")


def harmonies(voices: list[Part]) -> set[str]:
    """Voices in front that sing mostly while a busier one does."""
    def frames(x: Part) -> set[int]:
        return {i for a, b in x.sings or [] for i in range(int(a * 10), int(b * 10))}

    sung = {x.brief.name: frames(x) for x in voices if x.sings}
    return {name for name, mine in sung.items() if any(
        len(other) > 1.25 * len(mine) and len(mine & other) > 0.6 * len(mine) for who, other in sung.items() if who != name)}


def clean_up(part: Part, rate: int, style: StyleProfile) -> list:
    """Corrective filtering and dynamics, plus the user's tone requests."""
    role, adjust = style.tendency(part.brief.role), part.brief.adjust
    audio = np.sum(part.sounds, axis=0)
    first: list = []
    if part.sings and adjust.control > -1:
        first = [p.Gaps(playing_s=part.sings, reduce_db=REST_DB, reason=f"Turns this microphone down by {REST_DB:.0f} dB while "
                        "the singer rests, so it does not add a blurred copy of the band.")]
        audio = phrases.only(audio, rate, part.sings)  # everything below is judged by the singing alone
    spectrum = third_octave_db(audio, rate)
    lowest = lowest_note_hz(spectrum, role.lowest_note_hz)
    cutoff = round(float(np.clip(lowest * 0.7, 20, role.high_pass_max_hz)))
    ops = first + [p.HighPass(freq_hz=cutoff, reason=f"Removes rumble below the playing, which starts near {lowest:.0f} Hz.")]
    checks = [(MUD_HZ, style.mud_tolerance_db, "Muddiness")] if role.check_mud else []
    if role.check_harsh:
        checks.append((HARSH_HZ, style.harsh_tolerance_db, "Harshness"))
    for region, tolerance, problem in checks:
        cut = tone_cut(audio, rate, low=region[0], high=region[1], tolerance_db=tolerance,
                       max_cut_db=style.max_tone_cut_db, problem=problem)
        if cut:
            ops.append(cut)
    ops += requested_tone(adjust, spectrum) + [f.operation() for f in part.brief.filters]

    processed = chain.run(audio, rate, ops[len(first):])
    peaks = tame_peaks(processed, rate, max_db=role.max_peak_db * (1 + min(adjust.control, 0)))
    if peaks:
        ops.append(peaks)
        processed = chain.run(processed, rate, [peaks])
    voice = profiles.instruments()[part.brief.role].group == "Vocals"
    if voice or part.brief.focus:
        ride = fit_ride(processed, rate, amount=round(style.ride_amount * (1 + 0.5 * adjust.control) * (adjust.control > -1), 2), range_db=3.5)
        if ride:
            ops.append(ride)
            processed = chain.run(processed, rate, [ride])
    compressor = fit_compressor(processed, rate, above_spread_db=role.compress_above_spread_db - 3 * max(adjust.control, 0),
                                max_db=role.max_compression_db * (1 + adjust.control), ratio=2.5, attack_ms=adjust.attack_ms or role.attack_ms,
                                release_ms=role.release_ms, hpf=100)
    if compressor:
        ops.append(compressor)
    if voice and (softer := fit_de_esser(chain.run(processed, rate, [compressor] if compressor else []), rate, max_db=5 * (1 + min(adjust.control, 0)))):
        ops.append(softer)
    return ops


def requested_tone(adjust: PartAdjust, spectrum: np.ndarray) -> list:
    """Turn the user's tone requests into filters, aimed at where this part has its energy."""
    ops = []
    for amount, region, what in ((adjust.mud_db, MUD_HZ, "less mud"), (adjust.harsh_db, HARSH_HZ, "less harshness")):
        if amount:
            _, freq = band_excess(spectrum, *region)
            ops.append(p.Bell(freq_hz=round(freq), gain_db=amount, q=0.9, reason=f"You asked for {what}."))
    if adjust.presence_db:
        ops.append(p.Bell(freq_hz=2200, gain_db=adjust.presence_db, q=0.7,
                          reason=f"You asked for {'more' if adjust.presence_db > 0 else 'less'} presence."))
    if adjust.brightness_db:
        ops.append(p.Shelf(op="high_shelf", freq_hz=6000, gain_db=adjust.brightness_db,
                           reason=f"You asked for a {'brighter' if adjust.brightness_db > 0 else 'darker'} sound."))
    if adjust.warmth_db:
        ops.append(p.Bell(freq_hz=220, gain_db=adjust.warmth_db, q=0.6,
                          reason=f"You asked for {'more' if adjust.warmth_db > 0 else 'less'} warmth."))
    return ops


def _spread(count: int, edge: float) -> list[float]:
    return [0.0] if count == 1 else [float(v) for v in np.linspace(-edge, edge, count)]


def left_right_pairs(parts: list[Part]) -> list[tuple[Part, Part]]:
    """Two files named "... L" and "... R": the halves of one stereo recording, or two takes meant for the sides."""
    sides: dict[str, dict[str, Part]] = {}
    for x in parts:
        if x.mono_like and x.audible and (m := re.fullmatch(r"(.+?)[ _-]+(l|r|left|right)", x.brief.name.strip().lower())):
            sides.setdefault(m.group(1), {})[m.group(2)[0]] = x
    return [(pair["l"], pair["r"]) for pair in sides.values() if len(pair) == 2]


def choose_pans(parts: list[Part], style: StyleProfile, linked: set[str], notes: Notes) -> None:
    known = profiles.instruments()
    roles = [x.brief.role for x in parts if x.audible]
    fixed = set(linked)  # left where they are put here
    for left, right in left_right_pairs(parts):
        left.pan, right.pan = -PAIR_PAN, PAIR_PAN
        fixed |= {left.brief.name, right.brief.name}
        notes.decisions.append(f"Put {left.brief.name} and {right.brief.name} on their own sides, as their names say.")
    fixed |= {x.brief.name for x in parts if known[x.brief.role].centre
              and not (x.brief.focus and roles.count(x.brief.role) > 1)}
    mono = [x for x in parts if x.mono_like and x.audible and x.brief.name not in fixed]
    focus = [x for x in mono if x.brief.focus]
    others = [x for x in mono if not x.brief.focus]
    audible = sum(x.audible for x in parts)
    if linked:
        notes.decisions.append(f"Kept {' and '.join(x.brief.name for x in parts if x.brief.name in linked)} in the centre, "
                               "because they look like the same performance.")
    if audible == 2 and len(others) == 1 and len(focus) == 1:
        others[0].pan, focus[0].pan = -style.pair_pan, style.pair_pan * 0.6
        notes.decisions.append(f"Placed {others[0].brief.name} a little left and {focus[0].brief.name} a little right, "
                               "for separation without a lopsided mix.")
        if others[0].brief.role == "rhythm_guitar":
            notes.warnings.append("There is one mono rhythm take, so the mix cannot be truly wide. Recording a second "
                                  "take of the rhythm part and importing both is the honest way to get width.")
    elif audible > 1:
        if len(others) > 1:
            for x, pan in zip(others, _spread(len(others), style.doubles_pan), strict=True):
                x.pan = pan
            notes.decisions.append(f"Spread {len(others)} supporting parts across the stereo field.")
        if len(focus) > 1:
            for x, pan in zip(focus, _spread(len(focus), 0.3), strict=True):
                x.pan = pan
    for x in parts:
        if x.brief.adjust.pan is not None:
            x.pan = x.brief.adjust.pan


def lead_over_band_lu(lead: np.ndarray, band: np.ndarray, rate: int, spans=None) -> float | None:
    """How much louder the front is than the band, typically, while the front is heard. `spans` says when, if that is known."""
    a, b = (levels.window_loudness(x, rate) for x in (lead, band))
    if a.size < 20:
        return None
    heard = (a > np.percentile(a, 95) - 12) & (b > -70)
    if spans:
        middle = np.arange(a.size) * 0.1 + 0.2
        heard &= np.any([(middle >= start) & (middle <= stop) for start, stop in spans], axis=0)
    return float(np.median(a[heard] - b[heard])) if heard.sum() >= 20 else None


def presence_gap_db(lead: np.ndarray, backing: np.ndarray, rate: int) -> float | None:
    """How far the focus sits above the backing in the presence range while both play."""
    both = active_mask(lead, rate) & active_mask(backing, rate)
    if both.sum() < 20:
        return None

    def band(audio):
        sos = np.vstack([filters.high_pass(rate, PRESENCE_HZ[0], 24), filters.low_pass(rate, PRESENCE_HZ[1], 24)])
        return frame_rms_db(filters.apply(audio, sos), rate)[both]

    return float(np.median(band(lead) - band(backing)))


def plan_mix(brief: Brief, recordings: list[list[Recording]], rate: int, style: StyleProfile,
             say: Callable[[str, float], None] = lambda stage, done: None) -> tuple[p.MixPlan, Notes]:
    """`recordings` is one list per part, in the brief's order, already at the session rate."""
    notes = Notes()
    flat = [r for group in recordings for r in group]
    if not any(r.audible for r in flat):
        raise ValueError("Every track is silent, so there is nothing to mix.")
    tail = 0.0 if brief.dry else TAIL_S
    length = render.session_length([r.audio for r in flat], [m.offset_s for x in brief.parts for m in x.mics], rate, tail)

    # 1. Blend mics, then clean up each instrument against its own tone.
    def blend(about: PartBrief, heard: list[Recording]) -> tuple[Part, Notes]:
        own = Notes()
        return blend_mics(about, heard, rate, length, style, own), own

    parts = []
    for part, own in parallel.each(blend, brief.parts, recordings):
        parts.append(part)
        notes.decisions += own.decisions
        notes.warnings += own.warnings
    playing = [x for x in parts if x.audible]
    find_phrases(playing, rate, notes)

    def prepare(part: Part) -> None:
        if part.audible:
            part.operations = clean_up(part, rate, style)

    parallel.each(prepare, parts, done=lambda count: say(
        f"Deciding how to mix ({count} of {len(brief.parts)} instruments)", 0.5 * count / len(brief.parts)))

    linked: set[str] = set()
    halves = [{x.brief.name, y.brief.name} for x, y in left_right_pairs(playing)]
    prints = parallel.each(lambda x: mic_tools.Fingerprint(np.sum(x.sounds, axis=0), rate), playing)
    hears = []
    for i, a in enumerate(playing):
        for b, other in zip(playing[i + 1 :], prints[i + 1 :], strict=True):
            roles = {a.brief.role, b.brief.role}
            if "room" in roles or {a.brief.name, b.brief.name} in halves or not mic_tools.compare(prints[i], other).same_performance:
                continue
            if len(roles) == 2 and "other" not in roles:  # different instruments, so this is sound leaking between mics
                hears.append(f"{a.brief.name} and {b.brief.name}")
            else:
                linked |= {a.brief.name, b.brief.name}
                notes.warnings.append(f"{a.brief.name} and {b.brief.name} look like the same performance. If they are "
                                      "two mics on one instrument, put them in one part.")
    del prints
    if hears:
        notes.warnings.append(f"Some microphones hear each other: {', '.join(hears)}. Changing one also changes a little "
                              "of the other. That is normal when musicians play in one room.")
    choose_pans(parts, style, linked, notes)

    say("Balancing the instruments", 0.55)
    # 2. Balance by loudness: supporting parts share one level, and the focus sits above it.
    focus = [x for x in playing if x.brief.focus]
    backing = [x for x in playing if not x.brief.focus]

    along = harmonies([x for x in focus if profiles.instruments()[x.brief.role].group == "Vocals"])
    if along:
        notes.decisions.append(f"{' and '.join(x.brief.name for x in focus if x.brief.name in along)} mostly sing along with "
                               f"a busier voice, so they sit {5 * np.log10(len(along)) - HARMONY_LU:.1f} LU below it.")

    # A part that only plays for a moment should not turn the others down for the whole song.
    share = parallel.each(lambda x: float(active_mask(np.sum(x.sounds, axis=0), rate).mean()), backing)
    crowd = max(1.0, sum(min(1.0, s / (0.3 * max(*share, 1e-9))) for s in share)) if backing else 1.0

    def balance(x: Part) -> float:
        loudness = levels.integrated_loudness(x.audio, rate)
        if loudness is None:
            return 0.0
        target = WORKING_LUFS if x.brief.focus else WORKING_LUFS - 10 * np.log10(crowd)
        target += HARMONY_LU - 5 * np.log10(len(along)) if x.brief.name in along else 0.0
        target += profiles.instruments()[x.brief.role].level_lu
        return round(float(np.clip(target - loudness, -40, 24)), 2)

    parallel.each(lambda x: x.refresh(rate), parts)
    for x, fader in zip(playing, parallel.each(balance, playing), strict=True):
        x.fader = fader

    # However many parts share the front, what counts is how the front stands against the band while it is heard.
    if focus and backing:
        leads = [x for x in focus if x.brief.name not in along]
        spans = sorted(s for x in leads for s in x.sings or []) if all(x.sings for x in leads) else None
        ahead = lead_over_band_lu(sum(x.level for x in leads), sum(x.level for x in backing), rate, spans)
        for x in focus if ahead is not None else []:
            x.fader = round(x.fader + style.focus_lu - ahead, 2)

    # 3. Make room for the focus by easing the backing, rather than boosting the focus.
    if focus and backing:
        def gap() -> float | None:
            return presence_gap_db(sum(x.level for x in focus), sum(x.level for x in backing), rate)

        before = gap()
        if before is not None:
            cut = min(style.max_masking_cut_db, 0.6 * (style.presence_gap_db - before))

            def ease(x: Part) -> bool:
                already = -sum(op.gain_db for op in x.operations if op.op == "bell" and op.freq_hz >= 2000 and op.gain_db < 0)
                own_cut = round(min(cut, MAX_UPPER_MID_CUT_DB - already), 1)
                if own_cut < 0.5:
                    return False
                x.operations = x.operations + [p.Bell(
                    freq_hz=2400, gain_db=-own_cut, q=0.7,
                    reason=f"Makes room for {' and '.join(f.brief.name for f in focus)}, which sat {before:+.1f} dB "
                           "against the backing from 1.5 to 4 kHz.")]
                x.refresh(rate)
                # Make up only half the lost loudness. Making up all of it would undo the space just created.
                x.fader = round((x.fader + balance(x)) / 2, 2)
                return True

            eased = [x.brief.name for x, done in zip(backing, parallel.each(ease, backing), strict=True) if done]
            if eased:
                notes.decisions.append(f"Eased {' and '.join(eased)} by up to {cut:.1f} dB where the focus needs to speak. "
                                       f"Its margin there went from {before:+.1f} to {gap():+.1f} dB.")
            elif cut < 0.5:
                notes.decisions.append(f"The focus already sits {before:+.1f} dB above the backing in the presence "
                                       "range, so no space was carved for it.")

        # What easing the band could not do, the front does for itself, in moderation.
        after = gap()
        lift = 0.0 if after is None else round(min(style.max_presence_lift_db, 0.5 * (style.presence_gap_db - after)), 1)
        if lift >= 0.5:
            def raise_(x: Part) -> None:
                x.operations = x.operations + [p.Bell(freq_hz=2800, gain_db=lift, q=0.6, reason=(
                    f"Brings the words and the attack forward, because the band still covered them by {style.presence_gap_db - after:.1f} dB."))]
                x.refresh(rate)

            parallel.each(raise_, [x for x in focus if x.brief.adjust.presence_db >= 0])
            notes.decisions.append(f"Lifted {' and '.join(x.brief.name for x in focus)} by {lift:.1f} dB around 2.8 kHz, for clarity.")

    # 4. Keep left and right even, unless the user chose the positions.
    def sides() -> float:
        power = (sum(x.level for x in playing) ** 2).mean(axis=0)
        return float(10 * np.log10(max(power[0], 1e-15) / max(power[1], 1e-15)))

    if any(x.pan for x in parts) and all(x.brief.adjust.pan is None for x in parts):
        for _ in range(6):
            if abs(sides()) <= 2.0:
                break
            for x in parts:
                x.pan *= 0.75
            parallel.each(lambda x: x.refresh(rate), parts)

    # 5. The user's own level requests come last, so nothing compensates for them.
    for x in playing:
        x.fader = round(float(np.clip(x.fader + x.brief.adjust.level_db, -60, 24)), 2)

    plans = [p.PartPlan(
        name=x.brief.name, role=x.brief.role, mics=x.mics, operations=x.operations, fader_db=x.fader,
        pan=round(x.pan, 3), width=x.brief.adjust.width,
        reverb_send_db=None if brief.dry or not x.audible else float(np.clip(
            style.tendency(x.brief.role).reverb_send_db + x.brief.adjust.reverb_db, -40, 12))) for x in parts]

    say("Adding a shared room", 0.75)
    # 6. One shared room, set by loudness against the dry mix.
    room = None
    if not brief.dry:
        below = style.reverb_below_mix_lu - brief.reverb_db
        room = p.ReverbPlan(room_size=style.room_size, damping=style.damping, predelay_ms=style.predelay_ms,
                            low_cut_hz=250, high_cut_hz=6000, return_db=0,
                            reason=f"A shared room {below:.0f} LU below the dry mix, so the parts sound like one place.")
        # Measured with the style's own sends, so asking for more on one part does not turn the others down.
        usual = [x.model_copy(update={"reverb_send_db": style.tendency(x.role).reverb_send_db if y.audible else None})
                 for x, y in zip(plans, parts, strict=True)]
        wet = levels.integrated_loudness(render.render_reverb((x.level for x in parts), usual, room, rate), rate)
        if wet is not None:
            level = levels.integrated_loudness(sum(x.level for x in parts), rate) - below - wet
            room = room.model_copy(update={"return_db": round(float(np.clip(level, -60, 30)), 2)})

    say("Putting the mix together", 0.85)
    # 7. Headroom: one trim for everything.
    mix_plan = p.MixPlan(sample_rate=rate, tail_s=tail, parts=plans, reverb=room)
    for x in parts:  # a long song with many tracks takes gigabytes, and the render below needs the room
        x.sounds, x.audio, x._clean = [], None, None
    result = render.render_mix(mix_plan, [r.audio for r in flat])
    whole, *tracks = parallel.each(levels.true_peak_db, [result.mix, *result.tracks])
    trim = min(MIX_PEAK_DBTP - whole, TRACK_PEAK_DBTP - max(tracks))
    mix_plan = mix_plan.model_copy(update={"session_trim_db": round(float(np.clip(trim, -60, 40)) - 0.005, 2)})
    notes.render = result.at(mix_plan.session_trim_db)
    return p.MixPlan.model_validate(mix_plan.model_dump()), notes
