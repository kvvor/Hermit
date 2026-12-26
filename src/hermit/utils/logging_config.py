"""Logging setup with redaction of addresses and keys."""

import logging
import logging.handlers
import re
import sys
import threading
from pathlib import Path

#: Hexadecimal runs of at least 8 bytes, with or without ':' separators. Reticulum and LXMF
#: print addresses, message hashes and tickets this way.
_LONG_HEX = re.compile(r"(?<![0-9a-fA-F])(?:[0-9a-fA-F]{2}:?){8,}(?![0-9a-fA-F])")
_KEPT_DIGITS = 6
_ONION = re.compile(r"([a-z2-7]{6})[a-z2-7]{50}(?=\.onion)", re.IGNORECASE)
#: An invitation is a password. Not even a part of it is logged.
_INVITATION = re.compile(r"hermit://\S+", re.IGNORECASE)


def redact(text: str) -> str:
    """Shorten addresses and other long values, and remove invitations."""

    def shorten(match: re.Match[str]) -> str:
        return match.group(0).replace(":", "")[:_KEPT_DIGITS] + "…"

    text = _INVITATION.sub("hermit://…", text)
    return _LONG_HEX.sub(shorten, _ONION.sub(r"\1…", text))


class RedactingFormatter(logging.Formatter):
    """Apply :func:`redact` to the complete record, including tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(log_file: Path, *, debug: bool = False, console: bool = False) -> None:
    """Send application logs to a rotating file, and optionally to the console."""
    level = logging.DEBUG if debug else logging.INFO
    formatter = RedactingFormatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    handlers: list[logging.Handler] = [
        logging.handlers.RotatingFileHandler(
            log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
    ]
    # sys.stderr is None in a windowed PyInstaller build.
    if console and sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))

    root = logging.getLogger("hermit")
    for old in list(root.handlers):
        root.removeHandler(old)
        old.close()
    for handler in handlers:
        handler.setFormatter(formatter)
        root.addHandler(handler)
    root.setLevel(level)
    root.propagate = False


def install_exception_hooks() -> None:
    """Record unexpected exceptions from every thread instead of losing them."""
    log = logging.getLogger("hermit.crash")

    def on_exception(exc_type, exc, traceback) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, traceback)
            return
        log.critical("Unexpected exception", exc_info=(exc_type, exc, traceback))

    def on_thread_exception(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is SystemExit or args.exc_value is None:
            return
        name = args.thread.name if args.thread else "unknown"
        log.error(
            "Unexpected exception in thread %s",
            name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = on_exception
    threading.excepthook = on_thread_exception
