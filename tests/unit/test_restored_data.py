"""The data after an update that did not work: the old version has to be able to read them."""

import os
import sqlite3
import time
from contextlib import closing

import pytest

from fakes import ALICE, OfflineApplication, incoming
from hermit.config.paths import AppPaths
from hermit.core.errors import StorageError
from hermit.storage import migrations
from hermit.storage.database import Database, backup_file, restore_copy

OLD = migrations.MIGRATIONS
#: What a future version could do to the database.
NEW = (*OLD, ("CREATE TABLE future (id INTEGER PRIMARY KEY)", "DROP TABLE outbox"))


def convert(path, schema=NEW):
    database = Database(path, schema)
    database.execute("INSERT INTO settings (key, value) VALUES ('new', 'written by the new one')")
    database.close()


def version_of(path):
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("PRAGMA user_version").fetchone()[0]


@pytest.fixture
def paths(tmp_path):
    return AppPaths.resolve(tmp_path / "Профиль")


@pytest.fixture
def profile(paths):
    """A profile with a message. Returns when it was closed."""
    app = OfflineApplication(paths)
    app.open()
    app.create_profile("Me")
    app.start()
    app.contacts.add("Alice", ALICE)
    app.messaging.handle_incoming(incoming(ALICE, "Do not lose me"))
    assert texts(app) == ["Do not lose me"]
    app.close()
    return time.time()


def texts(app):
    return [message.content for message in app.messaging.history(ALICE, 10)]


def test_old_version_continues_with_its_copy(paths, profile):
    convert(paths.database_file)
    registry = (*migrations.REGISTRY_MIGRATIONS, ("CREATE TABLE future (id INTEGER)",))
    convert(paths.registry_file, registry)
    app = OfflineApplication(paths)
    with pytest.raises(StorageError, match="newer version"):
        app.open()

    app = OfflineApplication(paths, went_back_at=profile)
    app.open()
    app.start()
    try:
        assert not app.needs_profile and app.settings.current.display_name == "Me"
        assert texts(app) == ["Do not lose me"]
        # What the new version has written is not thrown away.
        assert len(app.set_aside) == 2
        assert all(version_of(file) > 0 and file.is_file() for file in app.set_aside)
        assert version_of(app.set_aside[1]) == len(NEW)
    finally:
        app.close()


def test_converted_data_are_only_replaced_after_a_failed_update(tmp_path):
    path = tmp_path / "hermit.db"
    Database(path).close()
    started = time.time()
    assert restore_copy(path, OLD, started) is None  # Nothing was converted.
    convert(path)
    content = path.read_bytes()
    # A copy from an earlier update must not replace newer messages.
    os.utime(backup_file(path, len(OLD)), (started - 500, started - 500))
    assert restore_copy(path, OLD, started) is None
    backup_file(path, len(OLD)).unlink()
    assert restore_copy(path, OLD, started) is None
    assert path.read_bytes() == content


def test_damaged_files_are_not_touched(tmp_path):
    path = tmp_path / "hermit.db"
    Database(path).close()
    convert(path)
    path.write_bytes(b"damaged" * 1000)
    assert restore_copy(path, OLD, 0) is None
    assert path.read_bytes() == b"damaged" * 1000
    assert not list(tmp_path.glob("*.newer*"))
