"""Shared fixtures. No test touches the real Hermit profile of the developer."""

import os
import re

import pytest

# UI tests must not open windows. Set before Qt is imported anywhere.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fakes import Services
from hermit.storage.database import Database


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
