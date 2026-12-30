"""Persian text folding shared by the index and the queries.

Both sides must go through :func:`fold`, otherwise the same word typed on two keyboards
("كتاب" / "کتاب", "می‌خواهم" / "می خواهم") would not match.
"""

from __future__ import annotations

import re
import unicodedata

ZWNJ = "\u200c"

_CHARS = str.maketrans(
    {
        **dict.fromkeys("يىئ", "ی"),
        "ك": "ک",
        **dict.fromkeys("أإٱآ", "ا"),
        "ؤ": "و",
        **dict.fromkeys("ةۀ", "ه"),
        "ء": None,
        "ـ": None,  # tatweel
        **{chr(0x06F0 + d): str(d) for d in range(10)},  # Persian digits
        **{chr(0x0660 + d): str(d) for d in range(10)},  # Arabic-Indic digits
    }
)
# Vowel marks and invisible direction controls.
_DROP = re.compile(
    "[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u200b\u200d-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)
_TOKEN = re.compile(r"[^\W_]+")
_PLURAL = r"(?:ها|های|هایی|هایم|هایت|هایش|هایمان|هایتان|هایشان)"
_JOIN_SUFFIX = re.compile(rf"(?<=\w) (?={_PLURAL}\b)")
_JOIN_PREFIX = re.compile(r"\b(ن?می) (?=\w{2,})")
_STRIP_PLURAL = re.compile(rf"(?<=\w\w){_PLURAL}$")


def fold(text: str) -> str:
    """Fold spelling variants. Lossy: for matching only, never for display."""
    text = unicodedata.normalize("NFKC", text).translate(_CHARS)
    text = _DROP.sub("", text).lower().replace(ZWNJ, "")
    text = " ".join(text.split())
    return _JOIN_PREFIX.sub(r"\1", _JOIN_SUFFIX.sub("", text))


def tokens(text: str) -> list[str]:
    """Folded word tokens, with Persian plural endings removed."""
    return [_STRIP_PLURAL.sub("", t) for t in _TOKEN.findall(fold(text))]
