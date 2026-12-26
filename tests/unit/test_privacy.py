"""Who can write, blocked users, and control over announcements."""

import pytest

from fakes import ALICE, BOB, OWN, incoming
from hermit.config.settings import MessagePolicy
from hermit.core import messaging_service
from hermit.core.errors import NetworkError, OwnAddressError, ValidationError
from hermit.core.events import MessageAdded
from hermit.models.contact import ContactState
from hermit.models.message import SignatureState
from hermit.models.network import LanStatus, NetworkPhase, NetworkStatus, TcpState, TcpStatus
from hermit.models.network_profile import NetworkMode
from hermit.network.controller import NetworkController


def receive(services, source, text="hello", message_id="m1", **values):
    services.messaging.handle_incoming(incoming(source, text, message_id, **values))


# --- Who can message me ---------------------------------------------------------------------------


def test_everyone_can_write_without_a_request(services):
    services.policy = MessagePolicy.EVERYONE
    receive(services, ALICE)
    contact = services.contacts.get(ALICE)
    assert contact.state is ContactState.ACCEPTED
    assert contact.display_name == "111111…1111"  # Not a name chosen by the stranger.
    assert len(services.events_of(MessageAdded)) == 1
    services.messaging.send(ALICE, "answer")


def test_everyone_still_means_verified_messages(services):
    services.policy = MessagePolicy.EVERYONE
    receive(services, ALICE, signature=SignatureState.INVALID)
    receive(services, BOB, signature=SignatureState.SOURCE_UNKNOWN)
    assert services.messaging.conversations() == []


def test_automatic_contacts_are_limited(services, monkeypatch):
    monkeypatch.setattr(messaging_service, "MAX_REQUESTS", 2)
    services.policy = MessagePolicy.EVERYONE
    for number in range(4):
        receive(services, f"{number:032x}", message_id=f"m{number}")
    assert len(services.messaging.conversations()) == 2
    # Renaming one shows that the user knows it. There is room for a stranger again.
    services.contacts.rename(f"{0:032x}", "First")
    receive(services, ALICE, message_id="m9")
    assert len(services.messaging.conversations()) == 3


def test_message_requests_wait_for_a_decision(services):
    receive(services, ALICE)
    assert services.contacts.get(ALICE).state is ContactState.REQUEST
    with pytest.raises(ValidationError, match="contacts"):
        services.messaging.send(ALICE, "answer")


def test_contacts_only_discards_strangers_silently(services):
    services.contacts.add("Bob", BOB)
    receive(services, ALICE, message_id="m0")  # Becomes a request before the change.
    services.events.clear()
    services.policy = MessagePolicy.CONTACTS
    receive(services, ALICE, "again", "m1")
    receive(services, "33" * 16, "hi", "m2")
    receive(services, "44" * 16, "hi", "m3", signature=SignatureState.SOURCE_UNKNOWN)
    assert services.events == []
    assert services.messaging.quarantined_count() == 0
    receive(services, BOB, "known", "m4")
    assert [e.message.content for e in services.events_of(MessageAdded)] == ["known"]


# --- Blocked users --------------------------------------------------------------------------------


def test_blocked_contact_is_hidden_and_comes_back_unchanged(services):
    services.connect()
    services.contacts.add("Alice", ALICE)
    receive(services, ALICE, "before", "m1")
    services.contacts.block(ALICE)
    assert services.transport.ignored == {ALICE}
    assert services.messaging.conversations() == []
    assert services.contacts.accepted() == []
    services.events.clear()
    receive(services, ALICE, "while blocked", "m2")
    assert services.events == []
    with pytest.raises(ValidationError, match="blocked"):
        services.messaging.send(ALICE, "hi")

    ((user),) = services.contacts.blocked()
    assert (user.lxmf_address, user.display_name) == (ALICE, "Alice")
    services.contacts.unblock(ALICE)
    assert services.transport.ignored == set()
    assert services.contacts.get(ALICE).display_name == "Alice"
    assert [m.content for m in services.messaging.history(ALICE, 10)] == ["before"]
    receive(services, ALICE, "after", "m3")
    assert len(services.messaging.history(ALICE, 10)) == 2


@pytest.mark.parametrize("policy", list(MessagePolicy))
def test_blocked_stranger_stays_blocked_with_every_setting(services, policy):
    receive(services, ALICE)
    services.contacts.block(ALICE)
    services.policy = policy
    services.events.clear()
    receive(services, ALICE, "again", "m2")
    receive(services, ALICE, "unverified", "m3", signature=SignatureState.SOURCE_UNKNOWN)
    assert services.events == []
    assert services.contacts.blocked()[0].lxmf_address == ALICE


def test_own_address_cannot_be_blocked(services):
    with pytest.raises(OwnAddressError):
        services.contacts.block(OWN)


# --- Announcements --------------------------------------------------------------------------------


class Announcer:
    """Stands in for LXMF and Reticulum, and counts announcements."""

    router = None
    address_ready = True

    def __init__(self):
        self.count, self.error = 0, None
        self.tcp = TcpStatus(TcpState.CONNECTED, "x:1")

    def announce(self):
        if self.error:
            raise self.error
        self.count += 1

    # ReticulumManager
    is_removed = False

    def poll(self): ...

    def check_isolation(self): ...

    def tor_status(self):
        return NetworkStatus().tor

    def onion_status(self):
        return NetworkStatus().onion

    def join_status(self):
        return NetworkStatus().joining

    def lan_status(self):
        return LanStatus()

    def tcp_status(self):
        return self.tcp

    def host_status(self):
        return NetworkStatus().host

    def membership(self):
        return NetworkStatus().membership


class Controlled:
    def __init__(self, auto):
        self.auto, self.network, self.announced = auto, Announcer(), 0
        self.controller = NetworkController(
            manager=self.network,
            lxmf=self.network,
            mode=NetworkMode.PUBLIC,
            ignored=list,
            auto_announce=lambda: self.auto,
            on_status=lambda _status: None,
            on_ready=lambda: None,
            on_announced=self._announced,
        )

    def _announced(self):
        self.announced += 1

    def poll(self, times=1):
        for _ in range(times):
            self.controller._poll()

    def reconnect(self):
        self.network.tcp = TcpStatus(TcpState.DISCONNECTED, "x:1")
        self.poll()
        self.network.tcp = TcpStatus(TcpState.CONNECTED, "x:1")
        self.poll()


def test_nothing_is_announced_while_the_option_is_off():
    controlled = Controlled(auto=False)
    controlled.poll(5)
    controlled.reconnect()
    controlled.controller._policy._pending = True
    controlled.poll(5)
    assert controlled.network.count == 0


def test_address_is_announced_after_start_while_the_option_is_on():
    controlled = Controlled(auto=True)
    controlled.poll(5)
    assert (controlled.network.count, controlled.announced) == (1, 1)
    controlled.auto = False
    controlled.reconnect()
    assert controlled.network.count == 1


def test_manual_announcement_is_sent_once_and_changes_no_setting():
    controlled = Controlled(auto=False)
    controlled.poll()
    controlled.controller.announce_now()
    controlled.poll(3)
    controlled.reconnect()
    assert (controlled.network.count, controlled.announced) == (1, 1)


def test_failed_announcement_is_never_reported_as_sent():
    controlled = Controlled(auto=False)
    with pytest.raises(NetworkError, match="Nobody is connected"):
        controlled.controller.announce_now()
    controlled.poll()
    controlled.network.error = NetworkError("The announcement could not be sent.")
    with pytest.raises(NetworkError, match="could not be sent"):
        controlled.controller.announce_now()
    controlled.auto = True
    controlled.poll()  # The automatic one fails quietly and is tried again.
    assert controlled.announced == 0
    controlled.network.error = None
    controlled.poll()
    assert controlled.announced == 1


def test_status_starts_without_evidence():
    assert Controlled(auto=True).controller.status.phase is NetworkPhase.INITIALIZING
