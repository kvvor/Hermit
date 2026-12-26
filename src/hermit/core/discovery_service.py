"""The list of users whose announcements this profile has received.

Reticulum processes announcements in any case, because it needs them for its routes. This service
only decides whether Hermit remembers and shows them. It sends nothing, and it does not need an
announcement of this user.

On a large network announcements arrive all the time. The network threads therefore only update a
table in memory. A thread of this service tells the interface about changes at most twice per
second, and writes them to the database every few seconds.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import replace

from hermit.config.settings import Settings
from hermit.core.errors import HermitError
from hermit.core.events import DiscoveryChanged, Event
from hermit.models.discovery import AnnouncedPeer, DiscoveredPeer
from hermit.storage.database import Database
from hermit.storage.discovery_repository import DiscoveryRepository

log = logging.getLogger(__name__)

_NOTIFY_SECONDS = 0.5
_SAVE_SECONDS = 5.0
_PRUNE_SECONDS = 600.0


class DiscoveryService:
    def __init__(
        self,
        database: Database,
        own_address: str,
        settings: Callable[[], Settings],
        publish: Callable[[Event], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._repository = DiscoveryRepository(database)
        self._own_address = own_address
        self._settings = settings
        self._publish = publish
        self._now = clock
        self._lock = threading.Lock()
        #: Whoever has announced last is at the end.
        self._peers: dict[str, DiscoveredPeer] = {}
        self._unsaved: set[str] = set()
        self._changed = threading.Event()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="hermit-discovery", daemon=True)

    # --- Lifecycle --------------------------------------------------------------------------------

    def start(self) -> None:
        settings = self._settings()
        if settings.discovery_enabled and settings.discovery_history:
            self._prune()
            loaded = self._repository.newest(settings.discovery_limit)
            with self._lock:
                self._peers = {peer.address: peer for peer in reversed(loaded)}
        self._thread.start()

    def stop(self) -> None:
        """Save what is left. Announcements that arrive later are ignored."""
        self._stopping.set()
        self._changed.set()
        if self._thread.is_alive():
            self._thread.join(5.0)
        self.flush()

    # --- Called on network threads ----------------------------------------------------------------

    def heard(self, announced: AnnouncedPeer) -> None:
        settings = self._settings()
        if (
            not settings.discovery_enabled
            or announced.address == self._own_address
            or self._stopping.is_set()
        ):
            return
        now = self._now()
        with self._lock:
            known = self._peers.get(announced.address)
            if announced.is_path_response:
                # It only tells something about the route. The user has not announced anything.
                if known is None or (known.hops, known.interface) == (
                    announced.hops,
                    announced.interface,
                ):
                    return
                peer = replace(known, hops=announced.hops, interface=announced.interface)
                self._peers[peer.address] = peer
            elif known is None:
                peer = DiscoveredPeer(
                    announced.address, announced.name, now, now, 1, announced.hops,
                    announced.interface,
                )  # fmt: skip
            else:
                peer = replace(
                    known,
                    display_name=announced.name,
                    last_announced=now,
                    announce_count=known.announce_count + 1,
                    hops=announced.hops,
                    interface=announced.interface,
                )
            if not announced.is_path_response:
                self._peers.pop(peer.address, None)
                self._peers[peer.address] = peer
            self._unsaved.add(peer.address)
            self._limit(settings.discovery_limit)
        self._changed.set()

    # --- Called by the user interface -------------------------------------------------------------

    def peers(self) -> list[DiscoveredPeer]:
        with self._lock:
            return list(self._peers.values())

    def get(self, address: str) -> DiscoveredPeer | None:
        with self._lock:
            return self._peers.get(address)

    def remove(self, address: str) -> None:
        """Forget one user. Contacts and messages are not touched."""
        with self._lock:
            self._peers.pop(address, None)
            self._unsaved.discard(address)
        self._repository.remove(address)
        self._publish(DiscoveryChanged())

    def clear(self) -> None:
        with self._lock:
            self._peers.clear()
            self._unsaved.clear()
        self._repository.clear()
        log.info("The list of discovered users was cleared")
        self._publish(DiscoveryChanged())

    def settings_changed(self) -> None:
        """Apply the settings for the display, the history and the limits."""
        settings = self._settings()
        with self._lock:
            if not settings.discovery_enabled:
                self._peers.clear()
                self._unsaved.clear()
            elif settings.discovery_history:
                self._unsaved.update(self._peers)
            self._limit(settings.discovery_limit)
        if settings.discovery_history:
            self.flush()
        else:
            self._repository.clear()  # "Do not save" also applies to what was saved before.
        self._prune()
        self._publish(DiscoveryChanged())

    # --- Internal ---------------------------------------------------------------------------------

    def flush(self) -> None:
        """Write all changes to the database, if the user wants a history."""
        with self._lock:
            unsaved = [self._peers[a] for a in self._unsaved if a in self._peers]
            self._unsaved.clear()
        settings = self._settings()
        if unsaved and settings.discovery_enabled and settings.discovery_history:
            self._repository.save(unsaved)

    def _limit(self, limit: int) -> None:
        """Forget the users that have been silent for the longest time. Needs the lock."""
        while len(self._peers) > limit:
            address = next(iter(self._peers))
            del self._peers[address]
            self._unsaved.discard(address)

    def _prune(self) -> None:
        settings = self._settings()
        lifetime = settings.discovery_retention.seconds
        oldest = self._now() - lifetime if lifetime is not None else None
        if settings.discovery_history and oldest is not None:
            with self._lock:
                old = [a for a, peer in self._peers.items() if peer.last_announced < oldest]
                for address in old:
                    del self._peers[address]
        self._repository.prune(oldest, settings.discovery_limit)

    def _run(self) -> None:
        saved_at = pruned_at = time.monotonic()
        while not self._stopping.is_set():
            has_changed = self._changed.wait(_SAVE_SECONDS)
            self._changed.clear()
            if self._stopping.is_set():
                return
            now = time.monotonic()
            try:
                if has_changed:
                    self._publish(DiscoveryChanged())
                if now - saved_at >= _SAVE_SECONDS:
                    self.flush()
                    saved_at = now
                if now - pruned_at >= _PRUNE_SECONDS:
                    self._prune()
                    pruned_at = now
            except HermitError as exc:
                log.error("The history of discovered users was not saved: %s", exc)
            except Exception:  # last resort of a thread
                log.exception("Discovered users could not be processed")
            self._stopping.wait(_NOTIFY_SECONDS)
