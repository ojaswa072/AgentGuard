import re
import string
import unicodedata

_ASCII_PUNCTUATION = frozenset(string.punctuation)
_WHITESPACE_RE = re.compile(r"\s+")


def _is_punctuation(ch: str) -> bool:
    return ch in _ASCII_PUNCTUATION or unicodedata.category(ch).startswith("P")


def normalize_text(text: str) -> str:
    """Lowercase, strip, remove ASCII and Unicode punctuation, and collapse whitespace."""
    without_punct = "".join(ch for ch in text if not _is_punctuation(ch))
    return _WHITESPACE_RE.sub(" ", without_punct.lower()).strip()
