"""Rules for contacts, message requests and blocked users."""

import time
from collections.abc import Callable

from hermit.core.errors import DuplicateContactError, OwnAddressError, ValidationError
from hermit.core.events import ConversationsChanged, Event
from hermit.core.transport import MessageTransport
from hermit.models.contact import BlockedUser, Contact, ContactState
from hermit.storage.database import Database
from hermit.storage.repositories import (
    BlockedUserRepository,
    ContactRepository,
    MessageRepository,
)
from hermit.utils.validation import normalize_address, validate_name


class ContactService:
    def __init__(
        self,
        database: Database,
        contacts: ContactRepository,
        messages: MessageRepository,
        blocked: BlockedUserRepository,
        own_address: str,
        publish: Callable[[Event], None],
    ) -> None:
        self._db = database
        self._contacts = contacts
        self._messages = messages
        self._blocked = blocked
        self._own_address = own_address
        self._publish = publish
        self._transport: MessageTransport | None = None

    def attach(self, transport: MessageTransport) -> None:
        self._transport = transport

    def get(self, address: str) -> Contact | None:
        return self._contacts.by_address(address)

    def is_accepted(self, address: str) -> bool:
        """True if the user knows this address and has not blocked it."""
        contact = self._contacts.by_address(address)
        is_contact = contact is not None and contact.state is ContactState.ACCEPTED
        return is_contact and not self.is_blocked(address)

    def accepted(self) -> list[Contact]:
        """All contacts that are not blocked, by name."""
        blocked = set(self.blocked_addresses())
        contacts = self._contacts.with_state(ContactState.ACCEPTED)
        return [contact for contact in contacts if contact.lxmf_address not in blocked]

    def known(self) -> list[Contact]:
        """All contacts and message requests, whether they are blocked or not."""
        return [c for state in ContactState for c in self._contacts.with_state(state)]

    def add(self, name: str, address_text: str) -> Contact:
        """Add a contact. Works offline and says nothing about reachability.

        An address that is only a message request or was blocked becomes a normal contact.
        """
        address = normalize_address(address_text)
        name = validate_name(name)
        if address == self._own_address:
            raise OwnAddressError("This is your own address.")
        existing = self._contacts.by_address(address)
        is_contact = existing is not None and existing.state is ContactState.ACCEPTED
        if is_contact and not self.is_blocked(address):
            raise DuplicateContactError(
                f"This address is already in your contacts as “{existing.display_name}”."
            )
        with self._db.transaction():
            contact = self._contacts.save(address, name, ContactState.ACCEPTED, time.time())
            self._blocked.remove(address)
        self._apply(address, blocked=False)
        return contact

    def rename(self, address: str, name: str) -> Contact:
        state = self._require(address).state
        contact = self._contacts.save(address, validate_name(name), state, time.time())
        self._publish(ConversationsChanged())
        return contact

    def delete(self, address: str, *, delete_history: bool = False) -> None:
        """Remove a contact. Messages stay unless the user explicitly chose otherwise."""
        with self._db.transaction():
            self._contacts.delete(address)
            if delete_history:
                self._messages.delete_conversation(address)
        self._publish(ConversationsChanged())

    def _require(self, address: str) -> Contact:
        contact = self._contacts.by_address(address)
        if contact is None:
            raise ValidationError("This contact no longer exists.")
        return contact

    # --- Blocking -----------------------------------------------------------------------------

    def block(self, address_text: str) -> None:
        """Discard everything from this address. The history and the contact are only hidden."""
        address = normalize_address(address_text)
        if address == self._own_address:
            raise OwnAddressError("This is your own address.")
        self._blocked.add(address, time.time())
        self._apply(address, blocked=True)

    def unblock(self, address: str) -> None:
        self._blocked.remove(address)
        self._apply(address, blocked=False)

    def is_blocked(self, address: str) -> bool:
        return self._blocked.contains(address)

    def blocked(self) -> list[BlockedUser]:
        return self._blocked.all()

    def blocked_addresses(self) -> list[str]:
        return [user.lxmf_address for user in self._blocked.all()]

    def _apply(self, address: str, *, blocked: bool) -> None:
        if self._transport is not None:
            self._transport.set_ignored(address, blocked)
        self._publish(ConversationsChanged())
