"""One onion service of version 3 that leads to a listener on this computer."""

import logging
import threading
from collections.abc import Callable

from hermit.models.tor import OnionState, OnionStatus
from hermit.network.tor.control import ControlConnection, ControlError
from hermit.utils.onion import is_onion_address

log = logging.getLogger(__name__)

KEY_TYPE = "ED25519-V3"


class OnionService:
    """The service belongs to the control connection, so it ends together with Hermit or Tor.

    Tor creates the key. ``save_key`` has to store it before anybody learns the address.
    """

    def __init__(
        self,
        target_port: int,
        virtual_port: int,
        key: str | None,
        save_key: Callable[[str, str], None],
    ) -> None:
        self._target_port, self._virtual_port = target_port, virtual_port
        self._key = key
        self._save_key = save_key
        self._lock = threading.Lock()
        self._address: str | None = None
        self._state = OnionState.WAITING_FOR_TOR
        self._was_published = False
        self._is_reachable = False
        self._problem: str | None = None
        #: Services that Tor has published before its answer with the address was read.
        self._published_early: set[str] = set()

    @property
    def status(self) -> OnionStatus:
        with self._lock:
            return OnionStatus(
                self._state, self._address, self._virtual_port, self._is_reachable, self._problem
            )

    def create(self, control: ControlConnection) -> None:
        """Create the service with its stored key, or let Tor create a new key."""
        with self._lock:
            self._state, self._problem = OnionState.CREATING, None
            self._published_early.clear()
        key = f"{KEY_TYPE}:{self._key}" if self._key else f"NEW:{KEY_TYPE}"
        flags = "Flags=DiscardPK " if self._key else ""
        try:
            lines = control.request(
                f"ADD_ONION {key} {flags}Port={self._virtual_port},127.0.0.1:{self._target_port}"
            )
            values = dict(line.split("=", 1) for line in lines if "=" in line)
            address = f"{values['ServiceID']}.onion"
            if not is_onion_address(address):
                raise ControlError("Tor has returned an invalid address.")
            if self._key is None:
                new_key = values["PrivateKey"].removeprefix(f"{KEY_TYPE}:")
                self._save_key(new_key, address)
                self._key = new_key
        except (ControlError, KeyError) as exc:
            log.error("The onion service could not be created: %s", type(exc).__name__)
            with self._lock:
                self._state = OnionState.FAILED
                self._problem = "Tor could not create the onion service."
            raise ControlError("The onion service could not be created.") from exc
        with self._lock:
            self._address, self._state = address, OnionState.PUBLISHING
            is_published = values["ServiceID"] in self._published_early
        log.info("The onion service was created and is being published")
        if is_published:
            self.handle_event(["HS_DESC", "UPLOADED", values["ServiceID"]])

    def remove(self, control: ControlConnection | None) -> None:
        address = self._address
        if control is not None and address is not None and not control.is_closed:
            try:
                control.request(f"DEL_ONION {address.removesuffix('.onion')}")
            except ControlError as exc:
                log.info("The onion service was not removed: %s", exc)
        with self._lock:
            self._state = OnionState.DISABLED
            self._is_reachable = False

    def interrupted(self) -> None:
        """Tor has ended, and the service with it."""
        with self._lock:
            if self._state is not OnionState.FAILED:
                self._state = (
                    OnionState.INTERRUPTED if self._was_published else OnionState.WAITING_FOR_TOR
                )
            self._is_reachable = False

    def confirmed_reachable(self) -> None:
        with self._lock:
            self._is_reachable = self._state is OnionState.PUBLISHED

    def handle_event(self, words: list[str]) -> bool:
        """``HS_DESC <action> <address> …`` from Tor. Return whether something has changed.

        Events arrive on another thread than the answer to :meth:`create`, and can overtake it.
        """
        if len(words) < 3 or words[1] != "UPLOADED":
            return False
        with self._lock:
            if self._state is OnionState.CREATING:
                self._published_early.add(words[2])
            elif self._state is OnionState.PUBLISHING and f"{words[2]}.onion" == self._address:
                self._state, self._was_published = OnionState.PUBLISHED, True
                log.info("The onion service is published")
                return True
        return False
