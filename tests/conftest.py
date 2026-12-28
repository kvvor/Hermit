"""Shared fixtures. No test touches the real Hermit profile of the developer."""

import hashlib
import os
import re

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# UI tests must not open windows. Set before Qt is imported anywhere.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fakes import Services
from hermit.network import guard
from hermit.storage.database import Database
from hermit.utils import dpapi


@pytest.fixture(autouse=True)
def kill_switch_of_this_test_only(monkeypatch):
    """Every test starts like a new process.

    Hermit never switches the kill switch off again. In the tests, many applications share one
    process, and the profile of an earlier one must not decide what a later one may do.
    """
    monkeypatch.setattr(guard, "_policy", None)


if not dpapi.AVAILABLE:
    # Hermit only stores passwords on Windows. The services around them are the same on every
    # system, so their tests get a protection that behaves like the one of Windows: only this
    # process can read the data. Whether Windows itself does that is tested on Windows.
    _KEY = AESGCM(os.urandom(32))

    def _protect(data: bytes, entropy: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + _KEY.encrypt(nonce, data, hashlib.sha256(entropy).digest())

    def _unprotect(data: bytes, entropy: bytes) -> bytes:
        try:
            return _KEY.decrypt(data[:12], data[12:], hashlib.sha256(entropy).digest())
        except (InvalidTag, ValueError) as exc:
            raise OSError("not protected by this user") from exc

    @pytest.fixture(autouse=True)
    def protection_for_tests(monkeypatch):
        monkeypatch.setattr(dpapi, "AVAILABLE", True)
        monkeypatch.setattr(dpapi, "protect", _protect)
        monkeypatch.setattr(dpapi, "unprotect", _unprotect)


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
