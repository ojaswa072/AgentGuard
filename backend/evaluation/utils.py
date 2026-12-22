import re
import string

_PUNCTUATION_TABLE = str.maketrans("", "", string.punctuation + "\u2018\u2019\u201c\u201d")
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Lowercase, strip, remove punctuation, and collapse whitespace."""
    without_punct = text.translate(_PUNCTUATION_TABLE)
    return _WHITESPACE_RE.sub(" ", without_punct.lower()).strip()
