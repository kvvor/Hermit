"""Shared fixtures. No test touches the real Hermit profile of the developer."""

import os
import re

import pytest

# UI tests must not open windows. Set before Qt is imported anywhere.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import protection
from fakes import Services
from hermit.network import guard
from hermit.storage.database import Database


@pytest.fixture(autouse=True)
def kill_switch_of_this_test_only(monkeypatch):
    """Every test starts like a new process.

    Hermit never switches the kill switch off again. In the tests, many applications share one
    process, and the profile of an earlier one must not decide what a later one may do.
    """
    monkeypatch.setattr(guard, "_policy", None)


@pytest.fixture(autouse=True)
def protection_for_tests(monkeypatch):
    protection.install(monkeypatch.setattr)


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / "test.db")
    yield db
    db.close()


@pytest.fixture
def services(database):
    return Services(database)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Tests with the public Tor network only run if somebody asks for them with ``-m tor``.

    Any other expression after ``-m`` would replace a default in the configuration.
    """
    if re.search(r"\btor\b", config.option.markexpr):
        return
    unwanted = [item for item in items if item.get_closest_marker("tor")]
    if unwanted:
        config.hook.pytest_deselected(items=unwanted)
        items[:] = [item for item in items if item not in unwanted]
