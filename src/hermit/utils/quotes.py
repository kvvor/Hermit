"""Short quotations of messages. This module does not load Reticulum."""

import unicodedata

from hermit.utils.text import clean_single_line

#: Length of a quotation on the screen and in the text for programs that do not know replies.
MAX_QUOTE_CHARS = 140
#: Limit for a quotation next to a reference. The recipient normally has the original, and a short
#: reply should still fit into one packet.
MAX_QUOTE_BYTES = 120

_ELLIPSIS = "…"
#: Characters that belong to the one before them.
_JOINER = "\u200d"
_ATTACHED = ("Mn", "Me", "Mc", "Sk")


def excerpt(text: str, limit: int = MAX_QUOTE_CHARS) -> str:
    """The beginning of a message in one line.

    A quotation at the start of the message itself is left out, so that quotations never grow.
    """
    lines = text.split("\n")
    own = next((n for n, line in enumerate(lines) if line.strip() and line[:1] != ">"), 0)
    # More characters than needed, because some of them are removed.
    beginning = "\n".join(lines[own:])[: 4 * limit]
    line = clean_single_line(beginning, limit=4 * limit)
    return line if len(line) <= limit else _cut(line, limit - 1) + _ELLIPSIS


def limit_bytes(text: str, limit: int = MAX_QUOTE_BYTES) -> str:
    """Shorten a text until it has at most ``limit`` bytes in UTF-8."""
    if len(text.encode("utf-8")) <= limit:
        return text
    room = limit - len(_ELLIPSIS.encode("utf-8"))
    kept = text.encode("utf-8")[:room].decode("utf-8", "ignore")
    return _cut(text, len(kept)) + _ELLIPSIS


def quotation(quote: str, author: str | None, text: str) -> str:
    """A reply for programs that only know plain text."""
    author = clean_single_line(author) if author else ""
    first = f"> {author}: {quote}" if author else f"> {quote}"
    return f"{first}\n\n{text}"


def _cut(text: str, length: int) -> str:
    """Cut without separating an accent or a part of an emoji from its base character."""
    while 0 < length < len(text) and _is_attached(text, length):
        length -= 1
    return text[:length].rstrip()


def _is_attached(text: str, index: int) -> bool:
    return (
        text[index] == _JOINER
        or text[index - 1] == _JOINER
        or unicodedata.category(text[index]) in _ATTACHED
    )
