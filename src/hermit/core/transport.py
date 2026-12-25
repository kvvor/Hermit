"""The network functions that the messaging services depend on.

``hermit.network.lxmf_service.LxmfService`` is the real implementation. Unit tests use a
fake one, which keeps the business rules testable without a network.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from hermit.models.message import DeliveryOutcome, IncomingMessage


@dataclass(frozen=True, slots=True)
class RouteInfo:
    """What the network stack currently knows about a remote address.

    A known route is not a sign that the recipient is online.
    """

    identity_known: bool = False
    hops: int | None = None
    #: Name from the last announcement. It is chosen by the remote side and not verified.
    claimed_name: str | None = None


class MessageTransport(Protocol):
    def network_available(self) -> bool:
        """True if at least one interface can carry packets."""

    def route_info(self, address: str) -> RouteInfo: ...

    def request_path(self, address: str) -> None:
        """Ask the network for a route. The answer also contains the identity."""

    def submit(
        self,
        address: str,
        text: str,
        timestamp: float,
        on_outcome: Callable[[DeliveryOutcome], None],
    ) -> str:
        """Hand a message to LXMF and return its protocol message id.

        ``on_outcome`` is called later, from another thread.
        """

    def verify(self, raw: bytes) -> IncomingMessage:
        """Check the signature of stored LXMF bytes again."""

    def set_ignored(self, address: str, ignored: bool) -> None: ...
