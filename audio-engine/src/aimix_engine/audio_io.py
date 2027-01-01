"""Reading, resampling and safely writing audio.

Audio is always a float64 array shaped (samples, channels).
Source files are only ever opened for reading.
"""

from __future__ import annotations

import base64
import hashlib
import os
import zlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr


class AudioFileError(ValueError):
    """A file cannot be used, with a message meant for the user."""


@dataclass(frozen=True)
class SourceInfo:
    path: Path
    sha256: str
    sample_rate: int
    channels: int
    frames: int
    subtype: str
    file_bytes: int

    @property
    def duration_s(self) -> float:
        return self.frames / self.sample_rate


def file_sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load_audio(path: str | Path) -> tuple[np.ndarray, SourceInfo]:
    path = Path(path)
    if not path.is_file():
        raise AudioFileError(f"File not found: {path}")
    try:
        audio, rate = sf.read(path, dtype="float64", always_2d=True)
        subtype = sf.info(path).subtype
    except (sf.LibsndfileError, RuntimeError) as exc:
        raise AudioFileError(f"Could not read '{path.name}'. It may be damaged or unsupported. ({exc})") from exc
    if audio.shape[0] == 0:
        raise AudioFileError(f"'{path.name}' contains no audio.")
    if audio.shape[1] > 2:
        raise AudioFileError(f"'{path.name}' has {audio.shape[1]} channels. Only mono and stereo are supported.")
    if not np.isfinite(audio).all():
        raise AudioFileError(f"'{path.name}' contains invalid sample values (NaN or infinity).")
    info = SourceInfo(path, file_sha256(path), rate, audio.shape[1], audio.shape[0], subtype, path.stat().st_size)
    return audio, info


def daw_position(path: Path) -> tuple[str, float] | None:
    """The program that wrote a WAV, and where the recording sat in its project in seconds.

    Many DAWs store this in the "bext" chunk (EBU Tech 3285). Returns None when the file does not say.
    """
    try:
        with open(path, "rb") as f:
            if f.read(12)[8:] != b"WAVE":
                return None
            stamp = rate = None
            while (stamp is None or rate is None) and len(head := f.read(8)) == 8:
                kind, size = head[:4], int.from_bytes(head[4:], "little")
                if kind == b"data" and size == 0xFFFFFFFF:  # very long files keep the real size elsewhere
                    return None
                start = f.tell()
                if kind == b"fmt ":
                    rate = int.from_bytes(f.read(8)[4:], "little")
                elif kind == b"bext" and size >= 346:
                    body = f.read(346)
                    stamp = body[256:288].split(b"\0")[0].decode("latin-1").strip(), int.from_bytes(body[338:346], "little")
                f.seek(start + size + size % 2)
            return (stamp[0], stamp[1] / rate) if stamp and rate else None
    except OSError:
        return None


FADE_S = 0.005


def arrange(audio: np.ndarray, rate: int, clips, others: dict[str, np.ndarray] | None = None) -> np.ndarray:
    """The track as the user cut and placed it, starting where the song does.

    `others` holds the other recordings on this track by file name, at the same rate and with as many channels.

    A cut gets a short fade so it cannot click. Two clips that still join up play on as if never split.
    """
    pieces, end = [], 0
    for i, clip in enumerate(clips):
        sound = others[clip.source.file] if clip.source else audio
        first, last = round(clip.from_s * rate), min(round(clip.to_s * rate), sound.shape[0])
        if last <= first:
            continue
        joined = bool(pieces) and pieces[-1][3] is sound and abs(clips[i - 1].to_s - clip.from_s) < 1e-4 and abs(
            clips[i - 1].at_s + clips[i - 1].to_s - clips[i - 1].from_s - clip.at_s) < 1e-4
        if joined:
            pieces[-1][2] = last
        else:
            pieces.append([max(round(clip.at_s * rate), end), first, last, sound])
        end = pieces[-1][0] + pieces[-1][2] - pieces[-1][1]
    if not pieces:
        raise AudioFileError("The chosen stretch lies after the end of the recording.")
    out = np.zeros((end, audio.shape[1]))
    for start, first, last, sound in pieces:
        piece = sound[first:last].copy()
        fade = min(int(FADE_S * rate), piece.shape[0] // 2)
        ramp = np.linspace(0, 1, fade, endpoint=False)[:, None]
        if first > 0:
            piece[:fade] *= ramp
        if last < sound.shape[0]:
            piece[piece.shape[0] - fade :] *= ramp[::-1]
        out[start : start + piece.shape[0]] = piece
    return out


SHAPE_PER_S = 100


def shape(audio: np.ndarray, rate: int) -> str:
    """The outline for drawing a waveform: a hundred peaks a second, each one byte (square root, so quiet detail survives)."""
    peak = np.abs(audio).max(axis=1)
    count = max(1, int(np.ceil(audio.shape[0] / rate * SHAPE_PER_S)))
    starts = np.minimum((np.arange(count) * rate / SHAPE_PER_S).astype(int), audio.shape[0] - 1)
    return base64.b64encode(np.round(np.sqrt(np.minimum(np.maximum.reduceat(peak, starts), 1)) * 255).astype(np.uint8).tobytes()).decode()


PLAYABLE = {"PCM_16", "PCM_24", "PCM_32", "FLOAT"}  # what the app's own player reads from a WAV


def playable(path: Path) -> bool:
    try:
        return path.suffix.lower() == ".wav" and sf.info(path).format in ("WAV", "WAVEX") and sf.info(path).subtype in PLAYABLE
    except (sf.LibsndfileError, RuntimeError):
        return False


def resample(audio: np.ndarray, rate_in: int, rate_out: int) -> np.ndarray:
    """High-quality linear-phase resampling that keeps time zero in place."""
    if rate_in == rate_out:
        return audio
    return soxr.resample(audio, rate_in, rate_out, quality="VHQ")


def write_wav(path: str | Path, audio: np.ndarray, rate: int, subtype: str = "PCM_24") -> None:
    """Write a WAV through a temporary file, then read it back to validate it.

    Never replaces an existing file. TPDF dither is added for 16-bit only; at 24 bits
    the rounding error is already far below any recording's noise floor.
    """
    path = Path(path)
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite {path}")
    if not np.isfinite(audio).all():
        raise ValueError(f"Refusing to write invalid sample values to {path.name}")
    peak = float(np.abs(audio).max(initial=0.0))
    if subtype != "FLOAT" and peak > 1.0:
        raise ValueError(f"{path.name} would clip (peak {20 * np.log10(peak):+.2f} dBFS)")
    if subtype == "PCM_16":
        # Seeded from the file name: repeatable, but different for each file.
        rng = np.random.default_rng(zlib.crc32(path.name.encode()))
        lsb = 1 / 32768
        audio = audio + (rng.random(audio.shape) - rng.random(audio.shape)) * lsb
        audio = np.clip(audio, -1.0, 1.0 - lsb)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    try:
        sf.write(tmp, audio, rate, subtype=subtype, format="WAV")
        check = sf.info(tmp)
        if (check.frames, check.channels, check.samplerate) != (audio.shape[0], audio.shape[1], rate):
            raise OSError(f"Validation failed after writing {path.name}")
        os.rename(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
