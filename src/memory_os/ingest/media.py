"""Read videos and sound files: the frames worth keeping, and the sound in pieces.

PyAV brings its own FFmpeg, so nothing has to be installed. Times are seconds from the start, as players show them.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import av
import numpy as np
from av.container import InputContainer
from PIL import Image

from memory_os.search.duplicates import fingerprint

VIDEO = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".3gp", ".mpg", ".mpeg", ".m2ts"}
AUDIO = {".mp3", ".m4a", ".ogg", ".oga", ".opus", ".wav", ".flac", ".aac", ".wma", ".amr"}
LIMIT = 4 * 3600  # seconds; what comes after is left out
RATE = 16_000
STEP = 1.0  # seconds between the frames that are looked at
LONGEST = 30.0  # seconds without a kept frame
# A frame is a new view if this much differs from the last kept one (docs/benchmarks.md has the comparison).
CHANGE_BITS = 20  # of the 64 in the fingerprint
CHANGE_COLOUR = 0.15  # mean difference of 8 x 8 colours, from 0 to 1
LOOK = 256  # pixels; enough to compare
MAX_BROKEN = 200  # packets that cannot be decoded, before the file counts as damaged


class MediaError(Exception):
    """The message is shown to the user."""


@dataclass(frozen=True)
class Scene:
    time: float
    image: Image.Image


class Media:
    """``with Media(path) as media:``"""

    def __init__(self, path: Path, threads: int = 0):
        self.path, self.threads = path, threads
        with self._open() as container:
            self.has_picture = _picture(container) is not None
            self.has_sound = bool(container.streams.audio)
            self.seconds = container.duration / av.time_base if container.duration else None
        if not (self.has_picture or self.has_sound):
            raise MediaError("There is no picture or sound in it")

    def _open(self) -> InputContainer:
        # Only this very file: some formats can name others, even on the network.
        return av.open(str(self.path), options={"protocol_whitelist": "file"})

    def scenes(self, begin: float = 0.0) -> Iterator[Scene]:
        """Upright frames that differ from the one before, from ``begin`` on."""
        kept = None
        with self._open() as container:
            stream = _picture(container)
            stream.codec_context.thread_type = "AUTO"
            stream.codec_context.thread_count = self.threads
            stream.codec_context.skip_frame = "NONREF"
            due = begin
            for frame, time in _decode(container, stream, begin):
                if time >= LIMIT:
                    return
                if time < due:
                    continue
                due = time + STEP
                scale = LOOK / max(frame.width, frame.height)
                small = frame.reformat(
                    max(8, int(frame.width * scale)), max(8, int(frame.height * scale))
                ).to_image()
                look = _look(small)
                if kept is None or time - kept[0] >= LONGEST or _differ(look, kept[1]):
                    kept = (time, look)
                    yield Scene(time, _upright(frame))

    def frame(self, time: float) -> Image.Image | None:
        """The picture shown at ``time``."""
        if not self.has_picture:
            return None
        with self._open() as container:
            stream = _picture(container)
            stream.codec_context.thread_type = "AUTO"
            last = None
            for frame, at in _decode(container, stream, time):
                if last is not None and at > time:
                    break
                last = frame
                if at >= time:
                    break
            return _upright(last) if last else None

    def sound(self, begin: float = 0.0) -> Sound:
        return Sound(self._open(), begin)

    def recorded_at(self) -> datetime | None:
        """Local time, if the camera has written it down."""
        with self._open() as container:
            text = container.metadata.get("creation_time")
        try:
            return datetime.fromisoformat(text).astimezone().replace(tzinfo=None) if text else None
        except (ValueError, OverflowError, OSError):
            return None


class Sound:
    """Mono sound at 16 kHz, read forwards."""

    def __init__(self, container: InputContainer, begin: float):
        self._container = container
        self._start = begin  # of the buffer
        self._buffer = np.empty(0, np.float32)
        self._blocks = self._read(begin)

    def __enter__(self) -> Sound:
        return self

    def __exit__(self, *_) -> None:
        self._container.close()

    def window(self, time: float, seconds: float = 30.0) -> np.ndarray:
        """From ``time`` on, which must not be less than before. Shorter at the end, empty after it."""
        blocks, have = [self._buffer], self._start + len(self._buffer) / RATE
        while have < time + seconds and (block := next(self._blocks, None)) is not None:
            blocks.append(block)
            have += len(block) / RATE
        sound = np.concatenate(blocks)
        self._buffer = sound[max(0, round((time - self._start) * RATE)) :]
        self._start = time
        return self._buffer[: round(seconds * RATE)]

    def _read(self, begin: float) -> Iterator[np.ndarray]:
        resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
        end = begin  # of what has been read
        for frame, time in _decode(self._container, self._container.streams.audio[0], begin):
            if time >= LIMIT:
                return
            if (
                time - end > 0.5
            ):  # a gap in the recording; without it everything later would seem too early
                yield np.zeros(round((time - end) * RATE), np.float32)
                end = time
            for part in resampler.resample(frame):
                block = part.to_ndarray()[0]
                early = round((begin - time) * RATE) if time < begin else 0
                block = block[early:]
                end += len(block) / RATE
                yield block
        for part in resampler.resample(None):
            yield part.to_ndarray()[0]


def _picture(container: InputContainer):
    covers = av.stream.Disposition.attached_pic  # the picture of an album is not a video
    return next((s for s in container.streams.video if not s.disposition & covers), None)


def _decode(container: InputContainer, stream, begin: float) -> Iterator[tuple]:
    """Frames with their times, from a little before ``begin``. Damaged packets are passed over."""
    start = (container.start_time or 0) / av.time_base
    if begin > 0:
        container.seek(int((begin + start) * av.time_base))
    broken = 0
    for packet in container.demux(stream):
        try:
            frames = packet.decode()
        except av.error.InvalidDataError:
            broken += 1
            if broken > MAX_BROKEN:
                raise
            continue
        for frame in frames:
            if frame.time is not None:
                yield frame, max(0.0, frame.time - start)


def _upright(frame: av.VideoFrame) -> Image.Image:
    image = frame.to_image()
    return image.rotate(frame.rotation, expand=True) if frame.rotation else image


def _look(image: Image.Image) -> tuple[int, np.ndarray]:
    small = image.resize((8, 8), Image.Resampling.BOX)
    return fingerprint(image), np.asarray(small, np.float32) / 255


def _differ(a: tuple[int, np.ndarray], b: tuple[int, np.ndarray]) -> bool:
    bits = ((a[0] ^ b[0]) & (2**64 - 1)).bit_count()
    return bits > CHANGE_BITS or float(np.abs(a[1] - b[1]).mean()) > CHANGE_COLOUR
