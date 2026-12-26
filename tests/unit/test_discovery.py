"""The list of users whose announcements were received."""

import threading
import time

import pytest

from fakes import ALICE, BOB
from hermit.config.settings import Settings
from hermit.core.discovery_service import DiscoveryService
from hermit.core.events import DiscoveryChanged
from hermit.models.contact import ContactState
from hermit.models.discovery import AnnouncedPeer, Freshness, Retention
from hermit.storage.database import Database
from hermit.storage.repositories import ContactRepository

ME = "ee" * 16


class World:
    """One profile with a clock that only moves when the test wants it."""

    def __init__(self, path, **settings) -> None:
        self.path, self.now = path, 1_800_000_000.0
        self.settings, self.events = Settings(**settings), []
        self.open()

    def open(self) -> None:
        self.database = Database(self.path)
        self.service = DiscoveryService(
            self.database, ME, lambda: self.settings, self.events.append, lambda: self.now
        )

    def reopen(self) -> None:
        self.service.stop()
        self.database.close()
        self.open()
        self.service.start()

    def change(self, **settings) -> None:
        self.settings = Settings(**settings)
        self.service.settings_changed()

    def hear(self, address=ALICE, name="Alice", **values) -> None:
        self.service.heard(AnnouncedPeer(address, name, **values))

    @property
    def stored(self) -> int:
        return self.database.query_one("SELECT count(*) AS n FROM discovered_peers")["n"]


@pytest.fixture
def world(tmp_path):
    world = World(tmp_path / "hermit.db")
    yield world
    world.service.stop()
    world.database.close()


def test_every_user_is_listed_once_with_the_newest_facts(world):
    world.hear(hops=3, interface="TCP")
    world.now += 100
    world.hear(name="Alice (new)", hops=1, interface="Tor")
    (peer,) = world.service.peers()
    assert (peer.display_name, peer.announce_count, peer.hops, peer.interface) == (
        "Alice (new)", 2, 1, "Tor",
    )  # fmt: skip
    assert peer.last_announced - peer.first_seen == 100


def test_unknown_facts_stay_unknown(world):
    world.hear(BOB, None)
    peer = world.service.get(BOB)
    assert (peer.display_name, peer.hops, peer.interface) == (None, None, None)


def test_name_disappears_when_it_is_no_longer_announced(world):
    world.hear()
    world.hear(name=None)
    assert world.service.get(ALICE).display_name is None


def test_own_address_and_answers_about_routes_are_no_discoveries(world):
    world.hear(ME, "Me")
    world.hear(is_path_response=True)
    assert world.service.peers() == []
    world.hear(hops=5)
    seen = world.service.get(ALICE)
    world.now += 1000
    world.hear(name="Old name", hops=2, is_path_response=True)
    peer = world.service.get(ALICE)
    assert peer.hops == 2
    assert (peer.last_announced, peer.announce_count, peer.display_name) == (
        seen.last_announced, 1, "Alice",
    )  # fmt: skip


def test_freshness_only_depends_on_the_last_announcement(world):
    world.hear()
    peer = world.service.get(ALICE)
    states = [peer.freshness(world.now + minutes * 60) for minutes in (0, 4, 5, 29, 30, 5000)]
    assert states == [Freshness.NEW] * 2 + [Freshness.RECENT] * 2 + [Freshness.OLD] * 2


def test_nothing_is_stored_without_consent(world):
    world.service.start()
    world.hear()
    world.reopen()
    assert world.service.peers() == [] and world.stored == 0


def test_history_survives_a_restart_and_its_end_deletes_it(world):
    world.change(discovery_history=True)
    world.hear(hops=2, interface="TCP")
    peer = world.service.get(ALICE)
    world.reopen()
    assert world.service.peers() == [peer]
    world.hear()
    assert world.service.get(ALICE).announce_count == 2
    world.change(discovery_history=False)
    assert world.stored == 0
    assert len(world.service.peers()) == 1  # Still visible in this session.


def test_disabled_discovery_remembers_nothing(world):
    world.hear()
    world.change(discovery_enabled=False)
    world.hear(BOB, "Bob")
    assert world.service.peers() == []


def test_limit_drops_those_who_are_silent_for_the_longest_time(world):
    world.change(discovery_limit=100, discovery_history=True)
    for number in range(150):
        world.now += 1
        world.hear(f"{number:032x}", f"User {number}")
        world.hear(f"{0:032x}", "Always there")
    names = {peer.display_name for peer in world.service.peers()}
    assert len(names) == 100 and "Always there" in names
    assert "User 149" in names and "User 5" not in names
    world.reopen()
    assert {peer.display_name for peer in world.service.peers()} == names


def test_old_entries_expire(world):
    world.change(discovery_history=True, discovery_retention=Retention.DAY)
    world.hear()
    world.now += 23 * 3600
    world.hear(BOB, "Bob")
    world.now += 2 * 3600
    world.reopen()
    assert [peer.address for peer in world.service.peers()] == [BOB]
    assert world.stored == 1
    world.change(discovery_history=True, discovery_retention=Retention.FOREVER)
    world.now += 400 * 86400
    world.reopen()
    assert len(world.service.peers()) == 1


def test_forgetting_users_does_not_touch_contacts(world):
    world.change(discovery_history=True)
    ContactRepository(world.database).save(ALICE, "Alice", ContactState.ACCEPTED, world.now)
    world.hear()
    world.hear(BOB, "Bob")
    world.service.flush()
    world.service.remove(BOB)
    assert [peer.address for peer in world.service.peers()] == [ALICE]
    world.service.clear()
    assert world.service.peers() == [] and world.stored == 0
    assert ContactRepository(world.database).by_address(ALICE) is not None


def test_flood_of_announcements_neither_blocks_nor_floods_the_interface(world):
    """20 000 announcements of 5 000 addresses from four threads."""
    world.change(discovery_history=True, discovery_limit=1000)
    world.events.clear()
    world.service.start()

    def flood(offset: int) -> None:
        for number in range(5000):
            world.hear(f"{(number + offset) % 5000:032x}", f"User {number}")

    started = time.monotonic()
    threads = [threading.Thread(target=flood, args=(n * 1250,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    duration = time.monotonic() - started
    assert duration < 5.0
    assert len(world.service.peers()) == 1000
    assert len(world.events) <= duration / 0.5 + 2
    assert all(isinstance(event, DiscoveryChanged) for event in world.events)


def test_profiles_do_not_share_discoveries(world, tmp_path):
    other = World(tmp_path / "other.db", discovery_history=True)
    world.change(discovery_history=True)
    world.hear()
    world.service.flush()
    other.reopen()
    assert other.service.peers() == [] and other.stored == 0
    other.service.stop()
    other.database.close()
