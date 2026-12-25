"""Which parts of the Hermit protocol the programs of other users understand.

Other LXMF programs must not get Hermit events, because they could show them as empty messages.
Nothing is sent until the program of the recipient has confirmed that it is able to read it.
"""

import logging
import time
from collections.abc import Callable

from hermit.core import protocol
from hermit.storage.repositories import PeerCapabilityRepository

log = logging.getLogger(__name__)

#: The other user may have changed the program since then.
CONFIRMED_SECONDS = 30 * 24 * 60 * 60
#: A program that did not answer may also have lost the request.
DENIED_SECONDS = 12 * 60 * 60


class Capabilities:
    def __init__(
        self, repository: PeerCapabilityRepository, clock: Callable[[], float] = time.time
    ) -> None:
        self._repository = repository
        self._clock = clock

    def supports(self, address: str, feature: str) -> bool | None:
        """Return ``None`` if it is not known, or not known any more."""
        entry = self._repository.get(address)
        if entry is None:
            return None
        support, updated_at = entry
        supported = feature in support.features
        age = self._clock() - updated_at
        if age > (CONFIRMED_SECONDS if supported else DENIED_SECONDS):
            return None
        return supported

    def learn(self, address: str, answer: object) -> None:
        """Store the answer of another program. ``None`` means that it did not answer."""
        support = protocol.parse_support(answer)
        self._repository.save(address, support, self._clock())
        log.info("A program of another user supports Hermit protocol %d", support.version)

    def used_by(self, address: str, feature: str) -> None:
        """An event of this kind has arrived, so an earlier denial is out of date.

        That says nothing about the other parts of the protocol. The program is asked again when
        something has to be sent.
        """
        if self.supports(address, feature) is False:
            self._repository.forget(address)
