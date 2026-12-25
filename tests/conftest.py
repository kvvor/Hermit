"""Shared fixtures. No test touches the real Hermit profile of the developer."""

import os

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
