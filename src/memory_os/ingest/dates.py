"""When was a picture taken, or a document written? EXIF first, then the file name, then the file's modification time.

Modification times change when files are copied, so the source is kept beside the date.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

import jdatetime
from PIL import Image

from memory_os.text_fa import fold

_EXIF_IFD, _DATE_TIME_ORIGINAL, _DATE_TIME = 0x8769, 0x9003, 0x0132
# Screenshot_20240512-143022, IMG_20240512_143022, IMG-20240512-WA0001, Screenshot 2024-05-12 at 14.30.22, ...
_IN_NAME = re.compile(
    r"(?<!\d)(\d{4})[-_.]?(\d{2})[-_.]?(\d{2})(?:(?:[-_ T]|\sat\s)+(\d{2})[-_.:]?(\d{2})(?:[-_.:]?(\d{2}))?)?(?!\d)"
)


def taken_at(
    path: Path,
    image: Image.Image | None,
    mtime: float,
    now: datetime | None = None,
    recorded: datetime | None = None,
) -> tuple[datetime, str]:
    """``recorded`` is the date inside a video; for a picture it is read from the EXIF data."""
    now = now or datetime.now()
    for source, value in (
        ("exif", _from_exif(image) if image else recorded),
        ("filename", from_name(path.stem)),
    ):
        if value and datetime(1990, 1, 1) <= value <= now + timedelta(days=1):
            return value, source
    return datetime.fromtimestamp(mtime).replace(microsecond=0), "mtime"


def _from_exif(image: Image.Image) -> datetime | None:
    try:
        exif = image.getexif()
        text = exif.get_ifd(_EXIF_IFD).get(_DATE_TIME_ORIGINAL) or exif.get(_DATE_TIME)
        return datetime.strptime(str(text).strip("\0 "), "%Y:%m:%d %H:%M:%S") if text else None
    except Exception:  # damaged EXIF is common and never a reason to skip the picture
        return None


def from_name(stem: str) -> datetime | None:
    for match in _IN_NAME.finditer(fold(stem)):
        year, month, day, hour, minute, second = (int(g or 0) for g in match.groups())
        try:
            if 1370 <= year <= 1450:  # a Persian (Jalali) date
                return jdatetime.datetime(year, month, day, hour, minute, second).togregorian()
            if year >= 1990:
                return datetime(year, month, day, hour, minute, second)
        except ValueError:
            continue  # eight digits that are not a date
    return None
