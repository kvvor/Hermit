"""The network functions that the messaging services depend on.

``hermit.network.lxmf_service.LxmfService`` is the real implementation. Unit tests use a
fake one, which keeps the business rules testable without a network.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from hermit.models.message import DeliveryOutcome, IncomingMessage, Reference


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
        extension: Mapping[str, object] | None = None,
        reply_to: Reference | None = None,
    ) -> str:
        """Hand a message to LXMF and return its protocol message id.

        ``extension`` is an event of the Hermit protocol. ``reply_to`` is transmitted in the
        reply fields of LXMF. ``on_outcome`` is called later, from another thread.
        """

    def ask_capabilities(self, address: str, on_answer: Callable[[bool, object], None]) -> None:
        """Ask the program of another user what it supports. The route must be known.

        ``on_answer`` is called once, from another thread. Its arguments are whether the other
        side could be reached, and the unchecked answer or ``None``.
        """

    def verify(self, raw: bytes) -> IncomingMessage:
        """Check the signature of stored LXMF bytes again."""

    def set_ignored(self, address: str, ignored: bool) -> None: ...
