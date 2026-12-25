import sqlite3
import threading

import pytest

from fakes import ALICE, BOB
from hermit.config.settings import MessagePolicy, SettingsService
from hermit.core.errors import StorageError, ValidationError
from hermit.models.message import DeliveryStatus
from hermit.storage.database import Database
from hermit.storage.migrations import LATEST_VERSION
from hermit.storage.repositories import MessageRepository, SettingsRepository


def receive(repository, peer, text, at, message_id=None):
    return repository.add_incoming(peer, message_id or f"{peer}{at}", text, None, at, at)


def test_new_database_has_the_latest_schema(database):
    assert database.query_one("PRAGMA user_version")[0] == LATEST_VERSION
    tables = {row["name"] for row in database.query("SELECT name FROM sqlite_master")}
    assert {"contacts", "messages", "settings", "quarantine"} <= tables
    assert {"groups", "group_members", "message_recipients", "blocked_users"} <= tables
    assert {"peer_capabilities", "outbox", "held_group_messages"} <= tables


def test_opening_again_does_not_migrate_again(tmp_path):
    path = tmp_path / "x.db"
    Database(path).close()
    database = Database(path)
    assert database.query_one("PRAGMA user_version")[0] == LATEST_VERSION
    database.close()


def test_failed_migration_leaves_the_old_version(tmp_path, monkeypatch):
    path = tmp_path / "x.db"
    Database(path).close()
    broken = (*__import__("hermit.storage.migrations", fromlist=["x"]).MIGRATIONS,)
    broken += (("CREATE TABLE extra (id INTEGER)", "THIS IS NOT SQL"),)
    monkeypatch.setattr("hermit.storage.migrations.MIGRATIONS", broken)
    monkeypatch.setattr("hermit.storage.migrations.LATEST_VERSION", len(broken))
    with pytest.raises(StorageError):
        Database(path)
    with sqlite3.connect(path) as raw:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == LATEST_VERSION
        assert raw.execute("SELECT * FROM sqlite_master WHERE name = 'extra'").fetchall() == []
    raw.close()


def test_database_of_a_newer_version_is_refused(tmp_path):
    path = tmp_path / "x.db"
    Database(path).close()
    raw = sqlite3.connect(path)
    raw.execute(f"PRAGMA user_version = {LATEST_VERSION + 1}")
    raw.close()
    with pytest.raises(StorageError, match="newer version"):
        Database(path)


def test_damaged_database_is_reported(tmp_path):
    path = tmp_path / "x.db"
    path.write_bytes(b"this is not a database" * 100)
    with pytest.raises(StorageError):
        Database(path)
    assert path.read_bytes().startswith(b"this is not")


def test_locked_database_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr("hermit.storage.database._BUSY_TIMEOUT_SECONDS", 0.05)
    database = Database(tmp_path / "x.db")
    other = sqlite3.connect(tmp_path / "x.db", isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    with pytest.raises(StorageError, match="locked"):
        MessageRepository(database).add_outgoing(ALICE, "text", 1.0)
    other.execute("ROLLBACK")
    assert MessageRepository(database).add_outgoing(ALICE, "text", 1.0).id
    other.close()
    database.close()


def test_transaction_rolls_back_completely(database):
    repository = MessageRepository(database)
    with pytest.raises(RuntimeError), database.transaction():
        repository.add_outgoing(ALICE, "one", 1.0)
        with database.transaction():
            repository.add_outgoing(ALICE, "two", 2.0)
        raise RuntimeError
    assert repository.page(ALICE, 10) == []


def test_messages_survive_a_restart(tmp_path):
    database = Database(tmp_path / "x.db")
    text = "Привет\n🌲 'quotes'; DROP TABLE messages; --"
    message = MessageRepository(database).add_outgoing(ALICE, text, 1_800_000_000.123456)
    database.close()
    database = Database(tmp_path / "x.db")
    assert MessageRepository(database).get(message.id) == message
    database.close()


def test_messages_are_ordered_by_local_time_and_paged(database):
    repository = MessageRepository(database)
    for number, at in enumerate((3.0, 1.0, 2.0, 2.0)):
        receive(repository, ALICE, str(at), at, message_id=f"message {number}")
        repository.add_outgoing(BOB, "other conversation", at)
    receive(repository, ALICE, "newest", 9.0)
    page = repository.page(ALICE, 2)
    assert [m.content for m in page] == ["3.0", "newest"]
    page = repository.page(ALICE, 10, before=page[0])
    assert [m.local_time for m in page] == [1.0, 2.0, 2.0]


def test_duplicate_incoming_message_is_not_stored(database):
    repository = MessageRepository(database)
    assert receive(repository, ALICE, "a", 1.0, "same") is not None
    assert receive(repository, ALICE, "a", 2.0, "same") is None
    assert len(repository.page(ALICE, 10)) == 1


def test_unread_count(database):
    repository = MessageRepository(database)
    receive(repository, ALICE, "a", 1.0)
    receive(repository, ALICE, "b", 2.0)
    receive(repository, BOB, "c", 3.0)
    repository.add_outgoing(ALICE, "mine", 4.0)
    assert repository.unread_count(ALICE) == 2
    assert repository.mark_read(ALICE) == 2
    assert (repository.unread_count(ALICE), repository.unread_count(BOB)) == (0, 1)


def test_delivered_is_final(database):
    repository = MessageRepository(database)
    message = repository.add_outgoing(ALICE, "a", 1.0)
    assert repository.set_status(message.id, DeliveryStatus.DELIVERED, protocol_id="p")
    assert repository.set_status(message.id, DeliveryStatus.FAILED, "late") is None
    stored = repository.get(message.id)
    assert (stored.delivery_status, stored.error_message) == (DeliveryStatus.DELIVERED, None)
    assert repository.restart(message.id) is None


def test_settings_are_validated_and_persisted(tmp_path):
    database = Database(tmp_path / "x.db")
    settings = SettingsService(SettingsRepository(database))
    assert settings.current.lan_enabled and not settings.current.tcp_enabled
    settings.update(
        display_name=" Алиса ",
        tcp_enabled=True,
        tcp_host="node.example.org",
        tcp_port=4242,
        lan_enabled=False,
        message_policy="contacts",
        last_announced_at=1_800_000_000.25,
    )
    with pytest.raises(ValidationError):
        settings.update(tcp_host="bad host\nenable_transport = Yes")
    with pytest.raises(ValidationError):
        settings.update(tcp_port=70000)
    with pytest.raises(ValueError):
        settings.update(message_policy="nobody")
    database.close()

    database = Database(tmp_path / "x.db")
    loaded = SettingsService(SettingsRepository(database)).current
    assert loaded == settings.current
    assert (loaded.display_name, loaded.tcp_host, loaded.tcp_port) == (
        "Алиса",
        "node.example.org",
        4242,
    )
    assert loaded.tcp_enabled and not loaded.lan_enabled
    assert loaded.message_policy is MessagePolicy.CONTACTS
    assert loaded.last_announced_at == 1_800_000_000.25
    database.close()


def test_concurrent_writers_do_not_lose_messages(database):
    repository = MessageRepository(database)

    def write(peer):
        for number in range(40):
            with database.transaction():
                receive(repository, peer, str(number), float(number))
                repository.mark_read(peer)

    threads = [threading.Thread(target=write, args=(f"{n:032x}",)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert database.query_one("SELECT COUNT(*) AS n FROM messages")["n"] == 240
