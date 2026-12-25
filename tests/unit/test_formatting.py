from datetime import date, datetime

import pytest

from hermit.ui import strings
from hermit.ui.formatting import day, initials, list_time


@pytest.mark.parametrize(
    ("name", "expected"),
    [("Alice", "A"), ("алиса смирнова", "АС"), ("A B C", "AC"), ("🌲", "🌲"), ("11aa…", "1")],
)
def test_initials(name, expected):
    assert initials(name) == expected


def test_day_names():
    today = date(2026, 12, 24)
    assert day(datetime(2026, 12, 24, 0, 1).timestamp(), today) == strings.TODAY
    assert day(datetime(2026, 12, 23, 23, 59).timestamp(), today) == strings.YESTERDAY
    assert "26" in day(datetime(2026, 11, 2).timestamp(), today)
    assert ":" in list_time(datetime(2026, 12, 24, 9, 5).timestamp(), today)
