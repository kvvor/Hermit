import pytest

from fakes import ALICE, BOB, OWN, incoming
from hermit.core.errors import (
    DuplicateContactError,
    InvalidAddressError,
    OwnAddressError,
    ValidationError,
)
from hermit.models.contact import ContactState


def test_add_contact_works_without_a_network(services):
    contact = services.contacts.add("  Alice  ", ALICE)
    assert contact.display_name == "Alice"
    assert contact.state is ContactState.ACCEPTED
    assert services.contacts.get(ALICE) == contact


@pytest.mark.parametrize(
    "text",
    [
        f"  {ALICE.upper()}\n",
        f"<{ALICE}>",
        ":".join(["11"] * 16),
        " ".join(["11111111"] * 4),
    ],
)
def test_supported_address_forms_are_normalized(services, text):
    assert services.contacts.add("Alice", text).lxmf_address == ALICE


@pytest.mark.parametrize("text", ["", "   ", "xyz", "1234", ALICE + "1", "g" * 32, ALICE * 2])
def test_invalid_address_is_rejected(services, text):
    with pytest.raises(InvalidAddressError):
        services.contacts.add("Alice", text)


def test_duplicate_and_own_address_are_rejected(services):
    services.contacts.add("Alice", ALICE)
    with pytest.raises(DuplicateContactError, match="Alice"):
        services.contacts.add("Someone", ALICE.upper())
    with pytest.raises(OwnAddressError):
        services.contacts.add("Me", OWN)


@pytest.mark.parametrize("name", ["", "   ", "\u202e\u200b", "x" * 65])
def test_invalid_name_is_rejected(services, name):
    with pytest.raises(ValidationError):
        services.contacts.add(name, ALICE)


def test_rename_contact(services):
    services.contacts.add("Alice", ALICE)
    assert services.contacts.rename(ALICE, "Алиса").display_name == "Алиса"
    assert services.contacts.get(ALICE).display_name == "Алиса"


def test_removing_a_contact_keeps_its_history_visible(services):
    services.contacts.add("Alice", ALICE)
    services.messaging.handle_incoming(incoming(ALICE))
    services.contacts.delete(ALICE)

    assert services.contacts.get(ALICE) is None
    assert [m.content for m in services.messaging.history(ALICE, 10)] == ["hello"]
    (conversation,) = services.messaging.conversations()
    assert conversation.peer_address == ALICE
    assert conversation.display_name is None


def test_history_is_deleted_only_on_explicit_request(services):
    for name, address in (("Alice", ALICE), ("Bob", BOB)):
        services.contacts.add(name, address)
        services.messaging.handle_incoming(incoming(address, message_id=name))
    services.contacts.delete(ALICE, delete_history=True)
    assert services.messaging.history(ALICE, 10) == []
    assert len(services.messaging.history(BOB, 10)) == 1


def test_ignored_sender_is_hidden_and_can_be_added_again(services):
    services.connect()
    services.messaging.handle_incoming(incoming(ALICE))
    services.contacts.ignore(ALICE)
    assert services.transport.ignored == {ALICE}
    assert services.contacts.ignored_addresses() == [ALICE]
    assert services.messaging.conversations() == []

    services.messaging.handle_incoming(incoming(ALICE, message_id="m2"))
    assert len(services.messaging.history(ALICE, 10)) == 1

    services.contacts.add("Alice", ALICE)
    assert services.transport.ignored == set()
    assert len(services.messaging.conversations()) == 1
