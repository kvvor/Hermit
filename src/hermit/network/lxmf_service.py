"""LXMF messaging through the official library."""

import logging
import threading
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

import LXMF
import RNS
from LXMF.LXMF import display_name_from_app_data
from RNS.Interfaces.AutoInterface import AutoInterface, AutoInterfacePeer
from RNS.Interfaces.TCPInterface import TCPClientInterface

from hermit.core.errors import NetworkError
from hermit.core.identity_service import LXMF_DELIVERY_ASPECT, delivery_address
from hermit.core.protocol import LXMF_ID_BYTES, MAX_QUOTE_CHARS_READ, NAMESPACE, read_quote
from hermit.core.transport import RouteInfo
from hermit.models.discovery import AnnouncedPeer
from hermit.models.message import DeliveryOutcome, IncomingMessage, Reference, SignatureState
from hermit.network.capability_query import REQUEST_PATH, CapabilityQuery
from hermit.network.outbound_interface import OutboundInterface
from hermit.utils.text import clean_single_line
from hermit.utils.validation import MAX_INCOMING_CHARS, plausible_timestamp

log = logging.getLogger(__name__)

#: Larger incoming transfers are refused by LXMF before they start.
INCOMING_LIMIT_KB = 256

_ATTACHMENT_FIELDS = (
    LXMF.FIELD_FILE_ATTACHMENTS,
    LXMF.FIELD_IMAGE,
    LXMF.FIELD_AUDIO,
    LXMF.FIELD_EMBEDDED_LXMS,
)
ATTACHMENT_NOTE = "This message had an attachment. This version of Hermit only shows text."
TRUNCATED_NOTE = "This message was too long and has been shortened."
UNREADABLE_NOTE = "The text of this message could not be read."


class LxmfService:
    """Owns the LXMF router and translates between LXMF objects and plain data."""

    def __init__(
        self,
        storage_parent: Path,
        identity: RNS.Identity,
        display_name: str,
        on_message: Callable[[IncomingMessage], None],
        on_announce: Callable[[str], None],
        network_available: Callable[[], bool],
        capabilities_for: Callable[[str], object | None],
        announce_name: Callable[[], bool] = lambda: True,
        on_peer: Callable[[AnnouncedPeer], None] = lambda _peer: None,
    ) -> None:
        self.address = delivery_address(identity)
        self._storage_parent = storage_parent
        self._identity = identity
        self._display_name = display_name
        self._on_message = on_message
        self._on_announce = on_announce
        self._network_available = network_available
        self._capabilities_for = capabilities_for
        self._announce_name = announce_name
        self._on_peer = on_peer
        self._announce_handler: _DeliveryAnnounceHandler | None = None
        self._router: LXMF.LXMRouter | None = None
        self._destination: RNS.Destination | None = None

    @property
    def router(self) -> LXMF.LXMRouter | None:
        return self._router

    def start(self, ignored: Iterable[str] = ()) -> None:
        """Create the router and register the delivery identity. Reticulum must be running."""
        try:
            # LXMF stores its state in a subdirectory "lxmf" of this path.
            router = _Router(
                self._handle_identified,
                identity=self._identity,
                storagepath=str(self._storage_parent),
                autopeer=False,
                delivery_limit=INCOMING_LIMIT_KB,
            )
            for address in ignored:
                router.ignore_destination(bytes.fromhex(address))
            # The callback must exist before the destination does. A message that arrives in
            # between would be confirmed to its sender and then lost.
            router.register_delivery_callback(self._handle_delivery)
            destination = router.register_delivery_identity(
                self._identity, display_name=self._display_name
            )
        except Exception as exc:
            log.exception("LXMF could not be started")
            raise NetworkError(
                "The LXMF messaging service could not be started. Details are in the log file."
            ) from exc
        if destination is None or destination.hash.hex() != self.address:
            raise NetworkError("The LXMF address does not match the local identity.")
        destination.register_request_handler(
            REQUEST_PATH, self._answer_capability_request, allow=RNS.Destination.ALLOW_ALL
        )
        self._router, self._destination = router, destination
        # Only now: LXMF does not answer path requests with the name if there was none before.
        self.update_announced_name()
        self._announce_handler = _DeliveryAnnounceHandler(self._handle_announce)
        RNS.Transport.register_announce_handler(self._announce_handler)
        log.info("LXMF %s started", LXMF.__version__)
        if not self.address_ready:
            threading.Thread(
                target=self._prepare_address, name="hermit-address", daemon=True
            ).start()

    @property
    def address_ready(self) -> bool:
        """True once the proof of work that Reticulum requires for this address exists."""
        return self._destination is not None and self._destination.stamp is not None

    def announce(self) -> None:
        """Publish the local address and display name to the connected network.

        Raises ``NetworkError`` unless at least one interface has sent the announcement.
        """
        router, destination = self._require()
        if not self.address_ready:
            raise NetworkError(
                "Your address is still being prepared. This happens once and can take a few "
                "minutes. Try again afterwards."
            )
        # The same data as in LXMRouter.announce, which does not report whether it was sent.
        app_data = router.get_announce_app_data(destination.hash)
        packet = destination.announce(app_data=app_data, send=False)
        if packet is None or packet.send() is False:
            raise NetworkError("The announcement could not be sent. Check the connection.")
        log.info("Local address announced")

    def set_display_name(self, name: str) -> None:
        self._display_name = name
        self.update_announced_name()

    def update_announced_name(self) -> None:
        """Use the current settings for the next announcement, and for answers to other nodes."""
        if self._destination is not None:
            self._destination.display_name = self._announced_name

    @property
    def _announced_name(self) -> str | None:
        return self._display_name if self._announce_name() else None

    def stop_listening(self) -> None:
        """Report no more announcements, because the profile is being closed."""
        handler, self._announce_handler = self._announce_handler, None
        if handler is not None:
            handler.is_active = False
            RNS.Transport.deregister_announce_handler(handler)

    # --- MessageTransport -----------------------------------------------------------------

    def network_available(self) -> bool:
        return self._router is not None and self._network_available()

    def route_info(self, address: str) -> RouteInfo:
        if self._router is None:
            return RouteInfo()
        target = bytes.fromhex(address)
        hops = None
        if RNS.Transport.has_path(target):
            hops = RNS.Transport.hops_to(target)
        elif self._router.delivery_link_available(target):
            hops = 1  # An open link to the recipient works without a path entry.
        return RouteInfo(
            identity_known=RNS.Identity.recall(target, _no_use=True) is not None,
            hops=hops,
            claimed_name=_claimed_name(target),
        )

    def request_path(self, address: str) -> None:
        RNS.Transport.request_path(bytes.fromhex(address))

    def submit(
        self,
        address: str,
        text: str,
        timestamp: float,
        on_outcome: Callable[[DeliveryOutcome], None],
        extension: Mapping[str, object] | None = None,
        reply_to: Reference | None = None,
    ) -> str:
        router, source = self._require()
        fields: dict[int, object] = {}
        if extension is not None:
            fields = {LXMF.FIELD_CUSTOM_TYPE: NAMESPACE, LXMF.FIELD_CUSTOM_DATA: dict(extension)}
        if reply_to is not None:
            fields[LXMF.FIELD_REPLY_TO] = bytes.fromhex(reply_to.message_id)
            if reply_to.quote:
                fields[LXMF.FIELD_REPLY_QUOTE] = reply_to.quote.encode("utf-8")
        message = LXMF.LXMessage(
            self._destination_of(address),
            source,
            text,
            title="",
            fields=fields or None,
            desired_method=LXMF.LXMessage.DIRECT,
        )
        # LXMF derives the message id from the content and this timestamp. Keeping it for
        # retries lets the recipient recognise a repeated message as a duplicate.
        message.timestamp = timestamp
        message.register_delivery_callback(lambda m: on_outcome(_outcome(m)))
        message.register_failed_callback(lambda m: on_outcome(_outcome(m)))
        router.handle_outbound(message)
        return message.hash.hex()

    def ask_capabilities(self, address: str, on_answer: Callable[[bool, object], None]) -> None:
        try:
            router, _ = self._require()
            CapabilityQuery(
                self._identity,
                self._destination_of(address),
                router.open_link_to(bytes.fromhex(address)),
                lambda link, silent: router.adopt(bytes.fromhex(address), link, silent),
                on_answer,
            )
        except Exception:  # the event is repeated later
            log.exception("The capabilities of another program could not be requested")
            on_answer(False, None)

    def verify(self, raw: bytes) -> IncomingMessage:
        return _to_incoming(LXMF.LXMessage.unpack_from_bytes(raw))

    def set_ignored(self, address: str, ignored: bool) -> None:
        if self._router is not None:
            target = bytes.fromhex(address)
            if ignored:
                self._router.ignore_destination(target)
            else:
                self._router.unignore_destination(target)

    # --- Internal ---------------------------------------------------------------------------

    def _handle_announce(self, target: bytes, *, is_path_response: bool) -> None:
        """An identity became known or a route changed. Called on a thread of RNS."""
        self._on_announce(target.hex())
        # The answer to a path request repeats an older announcement, which proves nothing new.
        hops, interface = None, None
        if RNS.Transport.has_path(target):
            hops = RNS.Transport.hops_to(target)
            interface = _interface_name(RNS.Transport.next_hop_interface(target))
        self._on_peer(
            AnnouncedPeer(target.hex(), _claimed_name(target), hops, interface, is_path_response)
        )

    def _require(self) -> tuple[LXMF.LXMRouter, RNS.Destination]:
        if self._router is None or self._destination is None:
            raise NetworkError("The network is not ready yet.")
        return self._router, self._destination

    def _prepare_address(self) -> None:
        """Compute the announce stamp of the local address. Takes about a minute, once.

        Reticulum nodes ignore announcements without this proof of work. RNS would compute
        it on demand, but on the same queue that serves path requests, which would block all
        discovery in the meantime. RNS stores the result, so later starts are immediate.
        """
        assert self._destination is not None
        log.info("Preparing the local address")
        try:
            # With send=False the announcement is only built, which includes the stamp.
            self._destination.announce(send=False)
        except Exception:
            log.exception("The local address could not be prepared")
        else:
            log.info("The local address is %s", "ready" if self.address_ready else "not ready")

    def _handle_identified(self, link: RNS.Link, identity: RNS.Identity) -> None:
        """A sender has proven its identity on an open link.

        LXMF programs do this right after their first message. The proof is a signature over
        the id of the link, and RNS has already checked it. It is worth as much as an
        announcement, so the first message of a stranger can be verified within seconds. The
        announcement may take minutes if the address of the sender is still being prepared.
        """
        destination = RNS.Destination.hash_from_name_and_identity(LXMF_DELIVERY_ASPECT, identity)
        if RNS.Identity.recall(destination, _no_use=True) is None:
            RNS.Identity.remember(link.link_id, destination, identity.get_public_key())
        self._on_announce(destination.hex())

    def _destination_of(self, address: str) -> RNS.Destination:
        """The LXMF address of another user. Its identity must be known."""
        target = bytes.fromhex(address)
        identity = RNS.Identity.recall(target)
        if identity is None:
            raise NetworkError("The identity of the recipient is not known yet.")
        destination = RNS.Destination(
            identity,
            RNS.Destination.OUT,
            RNS.Destination.SINGLE,
            *LXMF_DELIVERY_ASPECT.split("."),
        )
        if destination.hash != target:
            raise NetworkError("The recipient identity does not belong to this address.")

        # The other side can also ask on links that this node has opened to it. That matters if
        # there is no route back, because this node was not announced.
        def answer(_path, _data, _request_id, _link_id, _identity, _requested_at) -> object | None:
            return self._capabilities_for(address)

        destination.register_request_handler(REQUEST_PATH, answer, allow=RNS.Destination.ALLOW_ALL)
        return destination

    def _answer_capability_request(
        self, _path, _data, _request_id, _link_id, remote_identity, _requested_at
    ) -> object | None:
        """Called by RNS on its own thread. Without a proven identity there is no answer."""
        if remote_identity is None:
            return None
        address = RNS.Destination.hash_from_name_and_identity(LXMF_DELIVERY_ASPECT, remote_identity)
        return self._capabilities_for(address.hex())

    def _handle_delivery(self, message: LXMF.LXMessage) -> None:
        """Called by LXMF on one of its own threads."""
        try:
            self._on_message(_to_incoming(message))
        except Exception:  # remote data must never stop the receiver
            log.exception("An incoming message could not be processed")


class _Router(LXMF.LXMRouter):
    """Reports senders that identify themselves on a link, and does not miss fast answers."""

    def __init__(
        self, on_identified: Callable[[RNS.Link, RNS.Identity], None], **options: object
    ) -> None:
        self._on_identified = on_identified
        super().__init__(**options)

    def delivery_remote_identified(self, link: RNS.Link, identity: RNS.Identity) -> None:
        super().delivery_remote_identified(link, identity)
        self._on_identified(link, identity)  # RNS catches and logs exceptions of callbacks.

    def open_link_to(self, target: bytes) -> RNS.Link | None:
        """An open link on which the other side already knows who this node is.

        That is a link on which this node has identified itself, or one that the other side has
        opened to exactly this node.
        """
        own, other = self.direct_links.get(target), self.backchannel_links.get(target)
        if own is not None and getattr(own, "backchannel_identified", False):
            candidates = (own, other)
        else:
            candidates = (other,)
        for link in candidates:
            if link is not None and link.status == RNS.Link.ACTIVE:
                return link
        return None

    def adopt(self, target: bytes, link: RNS.Link, silent: RNS.Link | None) -> None:
        """Use an open link for messages in both directions, unless there already is one.

        ``silent`` is an earlier link without an answer. Messages would wait for it in vain. LXMF
        sends the ones that were on their way again, and the recipient ignores a second copy.
        """
        if silent is not None and self.direct_links.get(target) is silent:
            self.direct_links[target] = link
            self.delivery_link_established(link)
            silent.teardown()
        elif self.direct_links.setdefault(target, link) is link:
            self.delivery_link_established(link)

    def process_outbound(self, sender: object = None) -> None:
        """Be ready for answers on own links before LXMF identifies this node on them.

        LXMF does it the other way round. The recipient can answer as soon as it knows the
        sender, and RNS drops packets on a link without a handler. The answer then arrived
        only with a later retry.
        """
        for link in list(self.direct_links.values()):
            if link.callbacks.packet is None:
                self.delivery_link_established(link)
        super().process_outbound(sender)


class _DeliveryAnnounceHandler:
    """Reports announcements and path responses of LXMF delivery destinations."""

    aspect_filter = LXMF_DELIVERY_ASPECT
    receive_path_responses = True

    def __init__(self, callback: Callable[..., None]) -> None:
        self._callback = callback
        self.is_active = True

    def received_announce(
        self, destination_hash, announced_identity, app_data, announce_packet_hash, is_path_response
    ) -> None:
        if not self.is_active:
            return  # A thread of RNS that was started before the profile was closed.
        try:
            self._callback(destination_hash, is_path_response=bool(is_path_response))
        except Exception:  # runs on an RNS thread
            log.exception("An announcement could not be processed")


def _outcome(message: LXMF.LXMessage) -> DeliveryOutcome:
    if message.state == LXMF.LXMessage.DELIVERED:
        return DeliveryOutcome.DELIVERED
    if message.state == LXMF.LXMessage.REJECTED:
        return DeliveryOutcome.REJECTED
    # For direct messages LXMF stores the link id in ratchet_id when it transmits over an
    # established link. The recipient may have received such a message without us knowing.
    if message.ratchet_id is not None:
        return DeliveryOutcome.UNCONFIRMED
    return DeliveryOutcome.NOT_SENT


def _claimed_name(target: bytes) -> str | None:
    app_data = RNS.Identity.recall_app_data(target, _no_use=True)
    if not isinstance(app_data, bytes):
        return None
    try:
        name = display_name_from_app_data(app_data)
    except Exception:  # noqa: BLE001 - app_data is arbitrary remote data
        return None
    return clean_single_line(name) or None if isinstance(name, str) else None


def _interface_name(interface: object) -> str | None:
    """The kind of the interface. Its own name could contain an address."""
    if isinstance(interface, AutoInterface | AutoInterfacePeer):
        return "Local network"
    if isinstance(interface, OutboundInterface):
        return "Tor" if interface.uses_tor else "TCP"
    if isinstance(interface, TCPClientInterface):
        listener = getattr(interface, "parent_interface", None)
        is_onion = listener is not None and getattr(listener, "bind_ip", "") == "127.0.0.1"
        return "Tor" if is_onion else "TCP"
    return None


def _to_incoming(message: LXMF.LXMessage) -> IncomingMessage:
    """Reduce an LXMF message to plain values. Every field is untrusted remote data."""
    if message.signature_validated:
        signature = SignatureState.VALID
    elif message.unverified_reason == LXMF.LXMessage.SOURCE_UNKNOWN:
        signature = SignatureState.SOURCE_UNKNOWN
    else:
        signature = SignatureState.INVALID

    notes = []
    title, title_ok = _decode_text(message.title)
    content, content_ok = _decode_text(message.content)
    if not (title_ok and content_ok):
        notes.append(UNREADABLE_NOTE)
    # Some LXMF clients use titles. Show them as the first line instead of dropping them.
    text = "\n\n".join(part for part in (title.strip(), content.strip()) if part)
    if len(text) > MAX_INCOMING_CHARS:
        text = text[:MAX_INCOMING_CHARS]
        notes.append(TRUNCATED_NOTE)
    fields = message.fields if isinstance(message.fields, dict) else {}
    if any(field in fields for field in _ATTACHMENT_FIELDS):
        notes.append(ATTACHMENT_NOTE)

    return IncomingMessage(
        source_address=message.source_hash.hex(),
        protocol_message_id=message.hash.hex(),
        text=text,
        note=" ".join(notes) or None,
        sent_at=plausible_timestamp(message.timestamp),
        signature=signature,
        raw=bytes(message.packed),
        extension=_extension(fields),
        reply=_reply(fields),
    )


def _reply(fields: dict) -> Reference | None:
    """What the message answers. If the reference is unusable, only the reference is ignored."""
    original = fields.get(LXMF.FIELD_REPLY_TO)
    if not isinstance(original, bytes) or len(original) != LXMF_ID_BYTES:
        return None
    quote = fields.get(LXMF.FIELD_REPLY_QUOTE)
    if isinstance(quote, bytes):
        # Cut first, because other programs may quote the complete original.
        quote = quote[: 4 * MAX_QUOTE_CHARS_READ].decode("utf-8", "ignore")
    return Reference(original.hex(), quote=read_quote(quote))


def _extension(fields: dict) -> object | None:
    """The data of a Hermit event. An event without data is reported as an invalid one."""
    if fields.get(LXMF.FIELD_CUSTOM_TYPE) not in (NAMESPACE, NAMESPACE.encode()):
        return None
    data = fields.get(LXMF.FIELD_CUSTOM_DATA)
    return {} if data is None else data


def _decode_text(value: object) -> tuple[str, bool]:
    if value is None:
        return "", True
    if not isinstance(value, bytes):
        return "", False
    try:
        return value.decode("utf-8").replace("\r\n", "\n").replace("\x00", ""), True
    except UnicodeDecodeError:
        return "", False
