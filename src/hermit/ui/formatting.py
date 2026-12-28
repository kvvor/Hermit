"""Dates, times and initials for display. Times follow the regional format of the system."""

from datetime import date, datetime, timedelta

from PySide6.QtCore import QDate, QLocale, QTime

from hermit.ui import strings

_SHORT = QLocale.FormatType.ShortFormat


def clock(timestamp: float) -> str:
    moment = datetime.fromtimestamp(timestamp)
    return QLocale.system().toString(QTime(moment.hour, moment.minute), _SHORT)


def day(timestamp: float, today: date | None = None) -> str:
    value, today = datetime.fromtimestamp(timestamp).date(), today or date.today()
    if value == today:
        return strings.TODAY
    if value == today - timedelta(days=1):
        return strings.YESTERDAY
    return QLocale.system().toString(QDate(value.year, value.month, value.day), _SHORT)


def iso_day(text: str) -> str:
    """The day of a time like ``2026-12-28T12:00:00Z``. Empty if it is not readable."""
    try:
        return day(datetime.fromisoformat(text).timestamp())
    except (ValueError, OverflowError, OSError):
        return ""


def list_time(timestamp: float, today: date | None = None) -> str:
    """Time for messages of today, otherwise the day."""
    text = day(timestamp, today)
    return clock(timestamp) if text == strings.TODAY else text


def date_and_time(timestamp: float) -> str:
    return f"{day(timestamp)}, {clock(timestamp)}"


def time_ago(timestamp: float, now: float) -> str:
    return strings.time_ago(max(0.0, now - timestamp), day(timestamp))


def same_day(first: float, second: float) -> bool:
    return datetime.fromtimestamp(first).date() == datetime.fromtimestamp(second).date()


def initials(name: str) -> str:
    words = [word for word in name.split() if word[0].isalnum()]
    if not words:
        return name[:1].upper() or "?"
    return "".join(word[0] for word in (words[0], *words[1:][-1:])).upper()
