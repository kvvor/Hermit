"""Rules for contacts and message requests."""

import time
from collections.abc import Callable

from hermit.core.errors import DuplicateContactError, OwnAddressError, ValidationError
from hermit.core.events import ConversationsChanged, Event
from hermit.core.transport import MessageTransport
from hermit.models.contact import Contact, ContactState
from hermit.storage.database import Database
from hermit.storage.repositories import ContactRepository, MessageRepository
from hermit.utils.validation import normalize_address, validate_name


class ContactService:
    def __init__(
        self,
        database: Database,
        contacts: ContactRepository,
        messages: MessageRepository,
        own_address: str,
        publish: Callable[[Event], None],
    ) -> None:
        self._db = database
        self._contacts = contacts
        self._messages = messages
        self._own_address = own_address
        self._publish = publish
        self._transport: MessageTransport | None = None

    def attach(self, transport: MessageTransport) -> None:
        self._transport = transport

    def get(self, address: str) -> Contact | None:
        return self._contacts.by_address(address)

    def ignored_addresses(self) -> list[str]:
        return [c.lxmf_address for c in self._contacts.with_state(ContactState.IGNORED)]

    def add(self, name: str, address_text: str) -> Contact:
        """Add a contact. Works offline and says nothing about reachability.

        An address that is only a message request or was ignored becomes a normal contact.
        """
        address = normalize_address(address_text)
        name = validate_name(name)
        if address == self._own_address:
            raise OwnAddressError("This is your own address.")
        existing = self._contacts.by_address(address)
        if existing is not None and existing.state is ContactState.ACCEPTED:
            raise DuplicateContactError(
                f"This address is already in your contacts as “{existing.display_name}”."
            )
        return self._store(address, name, ContactState.ACCEPTED)

    def rename(self, address: str, name: str) -> Contact:
        return self._store(address, validate_name(name), self._require(address).state)

    def ignore(self, address: str) -> Contact:
        """Discard future messages from this sender. The history is kept."""
        return self._store(address, self._require(address).display_name, ContactState.IGNORED)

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

    def _store(self, address: str, name: str, state: ContactState) -> Contact:
        contact = self._contacts.save(address, name, state, time.time())
        if self._transport is not None:
            self._transport.set_ignored(address, state is ContactState.IGNORED)
        self._publish(ConversationsChanged())
        return contact
