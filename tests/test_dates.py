from datetime import datetime

import pytest
from PIL import Image

from memory_os.ingest.dates import from_name, taken_at

NOW = datetime(2026, 12, 30, 12)


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        ("Screenshot_20240512-143022", datetime(2024, 5, 12, 14, 30, 22)),
        ("Screenshot 2024-05-12 143022", datetime(2024, 5, 12, 14, 30, 22)),
        ("Screenshot 2024-05-12 at 14.30.22", datetime(2024, 5, 12, 14, 30, 22)),
        ("Screenshot from 2024-05-12 14-30-22", datetime(2024, 5, 12, 14, 30, 22)),
        ("IMG-20240512-WA0001", datetime(2024, 5, 12)),
        ("رسید ۱۴۰۳-۰۲-۲۳", datetime(2024, 5, 12)),
        ("invoice 12345678", None),
        ("IMG_0042", None),
        ("20241399", None),
    ],
)
def test_from_name(stem, expected):
    assert from_name(stem) == expected


def test_exif_wins_and_impossible_dates_are_skipped(tmp_path):
    image = Image.new("RGB", (4, 4))
    exif = image.getexif()
    exif[0x0132] = "2020:01:02 03:04:05"
    path = tmp_path / "IMG_20240512.jpg"
    image.save(path, exif=exif)
    with Image.open(path) as opened:
        assert taken_at(path, opened, 0, NOW) == (datetime(2020, 1, 2, 3, 4, 5), "exif")
    future = tmp_path / "20991231.jpg"
    mtime = datetime(2025, 1, 1).timestamp()
    assert taken_at(future, image.copy(), mtime, NOW)[1] in ("exif", "mtime")
    assert taken_at(future, Image.new("RGB", (4, 4)), mtime, NOW) == (datetime(2025, 1, 1), "mtime")
