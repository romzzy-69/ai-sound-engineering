"""Cutting and placing recordings, and the sound work that depends on when something plays."""

import base64

import numpy as np
import pytest
from helpers import RATE, create, part, plan_in_memory, read, save
from pydantic import ValidationError
from scipy.signal import butter, sosfilt
from synth import lead, rhythm

from aimix_engine import audio_io, identify, session
from aimix_engine.dsp import dynamics, levels, spatial
from aimix_engine.mastering import tone
from aimix_engine.mixing import decisions, phrases, planner
from aimix_engine.plan import Clip, MicPlan, SourceRef
from aimix_engine.service import PickedStretch


def clip(at, start, stop):
    return Clip(at_s=at, from_s=start, to_s=stop)


def test_clips_play_where_they_were_put():
    audio = lead(4)
    out = audio_io.arrange(audio, RATE, [clip(1, 0, 1.5), clip(3, 2, 3)])
    assert out.shape == (4 * RATE, 1)
    assert np.array_equal(out[RATE : int(2.49 * RATE)], audio[: int(1.49 * RATE)])
    assert np.array_equal(out[round(3.01 * RATE) : round(3.99 * RATE)], audio[round(2.01 * RATE) : round(2.99 * RATE)])
    assert not out[:RATE].any() and not out[int(2.5 * RATE) : 3 * RATE].any()
    # Cut in the middle of a note, yet no step that would click.
    assert abs(out[3 * RATE, 0]) == 0 and abs(out[int(2.5 * RATE) - 1, 0]) < 0.01


def test_a_split_that_is_not_moved_changes_nothing():
    audio = rhythm(4)
    assert np.array_equal(audio_io.arrange(audio, RATE, [clip(0, 0, 1.2345), clip(1.2345, 1.2345, 3), clip(3, 3, 4)]), audio)


def test_impossible_clips_are_refused():
    source = SourceRef(file="a.wav", sha256="0" * 64)
    for clips in ([clip(0, 0, 2), clip(1, 2, 3)], [clip(5, 0, 1), clip(0, 1, 2)], []):
        with pytest.raises(ValidationError):
            MicPlan(name="a", source=source, clips=clips)
    with pytest.raises(ValidationError):
        clip(0, 2, 2)
    with pytest.raises(audio_io.AudioFileError, match="after the end"):
        audio_io.arrange(lead(2), RATE, [clip(0, 5, 6)])


def stamp(path, samples, program=b"REAPER"):
    """Adds the position a DAW stores in its exports, before the audio as most of them do."""
    wav = path.read_bytes()
    body = bytes(256) + program.ljust(32, b"\0") + bytes(50) + samples.to_bytes(8, "little") + bytes(256)
    chunk = b"bext" + len(body).to_bytes(4, "little") + body
    path.write_bytes(b"RIFF" + (len(wav) - 8 + len(chunk)).to_bytes(4, "little") + b"WAVE" + chunk + wav[12:])


def test_parts_go_where_the_daw_had_them(tmp_path):
    folder = save(tmp_path / "in", Guitar=(rhythm(8), RATE), Banjo=(lead(2), RATE), Shaker=(rhythm(1, seed=4), RATE), Piano=(lead(2, seed=5), RATE))
    for name, at, program in (("Guitar", 100, b"REAPER"), ("Banjo", 105.25, b"REAPER"), ("Shaker", 9, b"ffmpeg")):
        stamp(folder / f"{name}.wav", round(at * RATE), program)
    assert audio_io.daw_position(folder / "Banjo.wav") == ("REAPER", 105.25)
    assert audio_io.daw_position(folder / "Piano.wav") is None
    parts, _, _ = identify.suggest([folder / f"{n}.wav" for n in ("Guitar", "Banjo", "Shaker", "Piano")])
    assert {f.name: f.offset_s for x in parts for f in x.files} == {"Guitar": 0, "Banjo": 5.25, "Shaker": 0, "Piano": 0}
    (folder / "junk.wav").write_bytes(b"RIFF\x10\0\0\0WAVEbext")
    assert audio_io.daw_position(folder / "junk.wav") is None


def test_unbelievable_positions_are_ignored():
    assert identify.places([("Recorder", 50000.0), ("Recorder", 36000.0)], [60, 60]) == [0, 0]  # the time of day
    assert identify.places([None, None], [1, 2]) == [0, 0]
    assert identify.places([("A", 7.0), ("A", 7.0), None], [9, 9, 9]) == [0, 0, 0]


def test_recordings_can_share_a_track(tmp_path):
    source = save(tmp_path / "in", song=(rhythm(8), RATE), one=(lead(2, start_s=0), RATE), two=(np.repeat(lead(1, seed=7, start_s=0), 2, axis=1), 44100))
    shared = part("Lead", "lead_guitar", source / "one.wav")
    shared.files[0].clips = [PickedStretch(at_s=1, from_s=0, to_s=2), PickedStretch(at_s=5, from_s=0, to_s=1, path=source / "two.wav")]
    made = create([part("Rhythm", "rhythm_guitar", source / "song.wav"), shared], tmp_path / "out")
    brief = session.load_brief(tmp_path / "out", 1)
    assert [c.source and c.source.file for c in brief.parts[1].mics[0].clips] == [None, "two.wav"]
    assert len(list((tmp_path / "out" / "Originals").iterdir())) == 3
    (one, _), (two, info) = session._load(tmp_path / "out", [brief.parts[0].mics[0], brief.parts[1].mics[0]])
    assert info.sample_rate == RATE and two.shape == (6 * RATE, 2)
    at = slice(int(1.1 * RATE), int(1.9 * RATE))
    assert np.allclose(two[at, 0], lead(2, start_s=0)[int(0.1 * RATE) : int(0.9 * RATE), 0] * np.sqrt(0.5), atol=1e-6)
    track = np.abs(read(made / "Processed tracks/02 one.wav")).max(axis=1)
    assert track[int(3.2 * RATE) : int(4.9 * RATE)].max() < 1e-4 < 0.01 < min(track[RATE : 3 * RATE].max(), track[5 * RATE : 6 * RATE].max())
    # A track whose own recording was dragged away becomes the other one's.
    shared.files[0].clips = shared.files[0].clips[1:]
    moved = session.import_parts([shared], tmp_path / "again").parts[0].mics[0]
    assert moved.source.file == "two.wav" and moved.clips[0].source is None


def test_outline_is_small_and_true():
    audio = np.zeros((RATE, 1))
    audio[RATE // 2] = -0.25
    drawn = np.frombuffer(base64.b64decode(audio_io.shape(audio, RATE)), np.uint8)
    assert drawn.size == 100 and drawn.argmax() == 50 and drawn[50] == 128 and np.count_nonzero(drawn) == 1


def test_a_short_part_lands_in_place_and_leaves_the_balance(tmp_path):
    source = save(tmp_path / "in", rhythm=(rhythm(10), RATE), lead=(lead(10), RATE), fill=(rhythm(2, seed=9), RATE))
    parts = [part("Rhythm", "rhythm_guitar", source / "rhythm.wav"), part("Lead", "lead_guitar", source / "lead.wav")]
    before = create(parts, tmp_path / "without")
    fill = part("Fill", "rhythm_guitar", source / "fill.wav")
    fill.files[0].clips = [clip(6, 0, 2)]
    after = create([*parts, fill], tmp_path / "with")
    track = np.abs(read(after / "Processed tracks/03 fill.wav")).max(axis=1)
    assert track[6 * RATE : 8 * RATE].max() > 0.01
    assert track[: 6 * RATE].max() < 1e-4 and track.size == read(before / "Master.wav").shape[0]  # the song got no longer
    told = [session.versions(tmp_path / name)[0] for name in ("without", "with")]
    heard = [read(folder / "Processed tracks/01 rhythm.wav")[: 5 * RATE] for folder in (before, after)]
    against = [levels.integrated_loudness(a, RATE) - v["levels"]["mix"]["lufs"] for a, v in zip(heard, told, strict=True)]
    assert abs(against[0] - against[1]) < 1.5  # two seconds of music do not turn the rhythm down for the whole song
    listen = read(tmp_path / "with" / told[1]["tracks"][2]["listen"])
    assert np.abs(listen[: 6 * RATE]).max() == 0 and np.abs(listen[6 * RATE :]).max() > 0.1  # the "original" is heard in place too


def voice(seconds, spans, seed=3):
    """Something with the rhythm and range of singing, only during `spans`."""
    rng, time = np.random.default_rng(seed), np.arange(int(seconds * RATE)) / RATE
    pitch = np.cumsum(220 * 2 ** (np.repeat(rng.integers(0, 8, int(seconds * 3) + 1), RATE // 3)[: time.size] / 12)) / RATE
    tone_ = sum(np.sin(2 * np.pi * pitch * k) / k for k in range(1, 12)) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * time))
    on = np.any([(time >= a) & (time < b) for a, b in spans], axis=0)
    return (0.2 * tone_ * np.convolve(on, np.ones(960) / 960, "same"))[:, None]


SUNG = [(3.0, 6.0), (9.0, 13.0), (16.0, 18.5)]


@pytest.mark.parametrize("leak", [0.0, 0.1])
def test_phrases_are_found_even_with_the_band_in_the_microphone(leak):
    band, sung = np.tile(rhythm(10), (2, 1)), voice(20, SUNG)
    noise = np.random.default_rng(1).normal(0, 1e-4, sung.shape)
    power = [phrases.voice_power(x, RATE) for x in (sung + leak * band + noise, band)]
    found = phrases.singing(power[0], power[1][:, None])
    assert found and len(found) == 3
    for (a, b), (start, stop) in zip(found, SUNG, strict=True):
        assert start - 0.6 < a <= start and stop <= b < stop + 0.9  # never cuts into the singing


def test_heavy_leakage_is_left_alone():
    band, sung = np.tile(rhythm(10), (2, 1)), voice(20, SUNG)
    power = [phrases.voice_power(x, RATE) for x in (sung + 0.25 * band, band)]
    assert phrases.singing(power[0], power[1][:, None]) is None  # too close to call, so nothing is turned down


def test_singing_together_is_never_taken_for_leakage():
    lead_voice, other = voice(20, SUNG), voice(20, [(9.0, 13.0)], seed=8)  # the second only ever sings with the first
    band = np.tile(rhythm(10), (2, 1))
    for leak in (0.0, 0.05):
        mics = [lead_voice + leak * (band + other), other + leak * (band + lead_voice), band]
        power = [phrases.voice_power(x, RATE) for x in mics]
        for me, spans in ((0, SUNG), (1, [(9.0, 13.0)])):
            found = phrases.singing(power[me], np.column_stack([x for i, x in enumerate(power) if i != me]))
            for start, stop in spans:
                assert any(a <= start + 0.1 and b >= stop - 0.1 for a, b in found)


def test_a_steady_part_has_no_phrases():
    power = phrases.voice_power(rhythm(10), RATE)
    assert phrases.singing(power, np.empty((power.size, 0))) is None


def test_gaps_fade_outside_the_phrases():
    gain = dynamics.gaps_gain_db(10 * RATE, RATE, [(2, 4), (4.2, 5), (7, 8)], 12)
    at = lambda s: gain[int(s * RATE)]  # noqa: E731
    assert at(1) == at(6) == at(9) == -12 and at(0) == -12
    assert all(at(s) == 0 for s in (2, 3, 4, 4.1, 4.5, 5, 7.01, 7.9))
    assert np.abs(np.diff(gain)).max() < 0.01


def test_ride_brings_phrases_closer_without_touching_notes():
    audio = np.concatenate([lead(6, seed=4) * 0.25, lead(6, seed=5)])
    op = decisions.fit_ride(audio, RATE, amount=0.5, range_db=4)
    gain = dynamics.ride_gain_db(audio, RATE, level_db=op.level_db, floor_db=op.floor_db, amount=0.5, range_db=4)
    assert gain[3 * RATE] > 2 and gain[9 * RATE] < -0.5 and np.abs(gain).max() <= 4.01
    assert np.abs(gain[RATE // 20 :] - gain[: -RATE // 20]).max() < 1.2  # dB in 50 ms: a slow hand
    assert decisions.fit_ride(rhythm(8), RATE, amount=0.5, range_db=4) is None


def test_de_esser_only_acts_on_sharp_sounds():
    sung = voice(10, [(0, 10)])
    hiss = sosfilt(butter(4, 6000, "highpass", fs=RATE, output="sos"), np.random.default_rng(5).normal(0, 1, RATE * 10))
    sharp = np.zeros(RATE * 10)
    for s in np.arange(0.5, 10, 0.7):
        sharp[int(s * RATE) : int((s + 0.1) * RATE)] = 1
    spoken = sung + 0.25 * (hiss * sharp)[:, None]
    assert decisions.fit_de_esser(sung, RATE, max_db=5) is None
    op = decisions.fit_de_esser(spoken, RATE, max_db=5)
    _, gain = dynamics.de_esser(spoken, RATE, freq_hz=op.freq_hz, threshold_db=op.threshold_db, max_db=op.max_db)
    during = 20 * np.log10(gain[np.roll(sharp, -RATE // 50).astype(bool) & sharp.astype(bool)])
    assert np.median(during) < -1.5 and during.min() >= -5.01
    assert np.median(gain[int(1.0 * RATE) : int(1.15 * RATE)]) > 0.98  # between them nothing happens


def test_the_singer_is_heard_over_the_band_and_harmonies_sit_below():
    time = 20
    band = [("Gtr", "acoustic_guitar", [("close", np.tile(rhythm(10), (2, 1)))], {}), ("Bass", "bass", [("close", np.tile(rhythm(10, seed=7), (2, 1)))], {})]
    singer, harmony = voice(time, SUNG), voice(time, [(9.0, 13.0)], seed=8)
    plan, _, out = plan_in_memory(*band, ("Vocals", "vocals", [("close", singer)], {}), ("Harmony", "vocals", [("close", harmony)], {}), style="neutral")
    assert [len(op.playing_s) for op in plan.parts[2].operations if op.op == "gaps"] == [3]
    lead_track, backing = out.tracks[2], out.tracks[0] + out.tracks[1]
    assert planner.lead_over_band_lu(lead_track, backing, RATE, SUNG) == pytest.approx(1.5, abs=1)
    together = [(9.0, 13.0)]
    ahead = [planner.lead_over_band_lu(out.tracks[i], backing, RATE, together) for i in (2, 3)]
    assert ahead[0] > ahead[1] + 1


def test_tone_moves_towards_records_and_never_makes_up_for_another_range():
    rng = np.random.default_rng(3)
    spectrum = np.fft.rfft(rng.normal(0, 1, 2**20))
    freqs = np.maximum(np.fft.rfftfreq(2**20, 1 / RATE), 20)

    def like(extra):
        wanted = np.interp(np.log2(freqs), np.log2(tone.THIRD_OCTAVES), tone.RECORDS_DB + extra) - 10 * np.log10(freqs)
        sound = np.fft.irfft(spectrum * 10 ** (wanted / 20))
        return np.repeat((sound / np.abs(sound).max() * 0.5)[:, None], 2, axis=1)

    f = tone.THIRD_OCTAVES
    assert tone.balance_tone(like(np.zeros(f.size)), RATE, darker_db=0, most_db=3, lows=True) == []
    dull = like(np.where(f > 5000, -9, 0))
    [top] = [op for op in tone.balance_tone(dull, RATE, darker_db=0, most_db=3, lows=True) if op.op == "high_shelf"]
    assert 1.5 <= top.gain_db <= 3
    thin = like(np.where(f < 130, -9, 0))
    assert any(op.op == "low_shelf" and op.gain_db > 1 for op in tone.balance_tone(thin, RATE, darker_db=0, most_db=3, lows=True))
    assert all(op.op != "low_shelf" for op in tone.balance_tone(thin, RATE, darker_db=0, most_db=3, lows=False))
    for sound in (dull, thin):
        assert all(op.gain_db > 0 for op in tone.balance_tone(sound, RATE, darker_db=0, most_db=3, lows=True))


def test_the_room_is_dense_even_and_dies_away():
    room = spatial.room(RATE, 0.4, 0.5)
    energy = np.array([(room[int(t * RATE) : int((t + 0.1) * RATE)] ** 2).sum() for t in (0.1, 0.3, 0.5, 0.8)])
    assert (np.diff(10 * np.log10(energy)) < -3).all()
    left, right = room[int(0.1 * RATE) :].T
    assert abs(left @ right) / np.sqrt((left @ left) * (right @ right)) < 0.1  # wide
    assert np.array_equal(room, spatial.room(RATE, 0.4, 0.5))
