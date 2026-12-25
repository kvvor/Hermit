"""Clean-up of short texts. This module does not load Reticulum."""

import re
import unicodedata

MAX_NAME_LENGTH = 64


def clean_single_line(text: str, limit: int = MAX_NAME_LENGTH) -> str:
    """Collapse whitespace and drop control and direction-override characters."""
    # Joiners stay because emoji and some scripts need them.
    kept = (
        " " if ch.isspace() else ch
        for ch in text
        if ch.isspace()
        or ch in "\u200c\u200d"
        or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn")
    )
    return re.sub(r" +", " ", "".join(kept)).strip()[:limit].strip()
