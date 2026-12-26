"""Invitation links, and the decisions of the host about them."""

import base64
import json
import threading
from dataclasses import replace

import pytest
import RNS

from hermit.core import invitations
from hermit.core.access_service import AccessService
from hermit.core.errors import ValidationError
from hermit.core.events import MembersChanged
from hermit.core.identity_service import address_of_key
from hermit.models.access import Admission, Invitation, InvitationState, MemberState
from hermit.models.network_profile import AccessMode, Transport
from hermit.storage.database import Database

ONION = "2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion"
NOW = 1_800_000_000.0
HOST = RNS.Identity()


def template(**values) -> Invitation:
    return Invitation(
        **{
            "network_id": "friends-1",
            "network_name": "Friends",
            "access": AccessMode.MEMBERS,
            "transport": Transport.TOR,
            "host_key": HOST.get_public_key().hex(),
            "created_at": NOW,
            "host": ONION,
            "port": 4242,
            "id": invitations.new_id(),
            "token": invitations.new_token(),
        }
        | values
    )


def sign_document(document: object, version: int = 1, identity=HOST) -> str:
    """A link with any content and a valid signature."""
    signed = bytes([version]) + json.dumps(document).encode()
    data = signed + identity.sign(b"hermit-invitation-v1:" + signed)
    return invitations.PREFIX + base64.urlsafe_b64encode(data).decode().rstrip("=")


def document_of(link: str) -> dict:
    data = link.removeprefix(invitations.PREFIX)
    return json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))[1:-64])


# --- Links ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "contents",
    [
        template(),
        template(expires_at=NOW + 3600, network_name="Друзья 🏕️"),
        template(transport=Transport.DIRECT, host="node.example.org"),
        template(access=AccessMode.PASSWORD, id="", token="", password="correct-horse-battery"),
        template(
            access=AccessMode.PASSWORD, id="", token="", password="correct-horse-battery",
            transport=Transport.DIRECT, host="", port=0,
        ),
    ],
)  # fmt: skip
def test_link_is_read_as_it_was_written(contents):
    link = invitations.encode(contents, HOST.sign)
    assert link.startswith("hermit://join/") and len(link) < 700
    assert invitations.decode(f"  {link[:90]}\r\n  {link[90:]}\n") == contents
    assert contents.token == "" or contents.token not in repr(contents)
    assert "correct-horse" not in repr(contents)


def test_link_of_a_managed_network_does_not_contain_the_password():
    document = document_of(invitations.encode(template(), HOST.sign))
    assert set(document) == set("nlarkchpit")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "not a Hermit invitation"),
        ("https://example.org", "not a Hermit invitation"),
        ("hermit://run/calc.exe", "not a Hermit invitation"),
        ("hermit://join/", "damaged"),
        ("hermit://join/%%%", "damaged"),
        ("hermit://join/" + "A" * 200, "damaged"),
        ("hermit://join/" + "B" * 5000, "damaged"),
        (sign_document({}, version=2), "newer version"),
        (sign_document([]), "damaged"),
        (sign_document("x" * 100), "damaged"),
    ],
)
def test_text_that_is_no_invitation_is_explained(text, message):
    with pytest.raises(ValidationError, match=message):
        invitations.decode(text)


@pytest.mark.parametrize(
    "change",
    [
        {"n": "a b"}, {"n": None}, {"n": 5}, {"l": ""}, {"l": "\u202e\u0007"}, {"l": ["x"]},
        {"a": "admin"}, {"r": "carrier-pigeon"}, {"r": "direct"}, {"h": "x" * 56 + ".onion"},
        {"h": "a b"}, {"h": "x" * 600}, {"h": ""}, {"p": 0}, {"p": 70000}, {"p": "4242"},
        {"p": True}, {"p": 1.5}, {"k": "AAAA"}, {"k": None}, {"i": "AA"}, {"t": ""}, {"c": -1},
        {"c": 2**60}, {"e": "tomorrow"},
    ],
)  # fmt: skip
def test_signed_but_invalid_values_are_refused(change):
    document = document_of(invitations.encode(template(), HOST.sign)) | change
    with pytest.raises(ValidationError):
        invitations.decode(sign_document(document))


def test_changed_link_is_noticed():
    """Whoever passes a link on cannot lead the reader to another host."""
    link = invitations.encode(template(), HOST.sign)
    document = document_of(link)
    data = base64.urlsafe_b64decode(link.removeprefix(invitations.PREFIX) + "==")
    other = data.replace(b"Friends", b"Enemies")
    forged = invitations.PREFIX + base64.urlsafe_b64encode(other).decode().rstrip("=")
    with pytest.raises(ValidationError, match="signature"):
        invitations.decode(forged)
    with pytest.raises(ValidationError, match="signature"):
        invitations.decode(sign_document(document, identity=RNS.Identity()))


def test_name_of_a_network_cannot_disguise_itself():
    link = sign_document(
        document_of(invitations.encode(template(), HOST.sign)) | {"l": "Good\u202eevil\n\x07" * 40}
    )
    name = invitations.decode(link).network_name
    assert len(name) <= 64 and name.isprintable()


# --- Decisions of the host ------------------------------------------------------------------------


class Host:
    def __init__(self, path) -> None:
        self.path, self.now, self.blocked = path, NOW, set()
        self.events, self.disconnected = [], []
        self.open()

    def open(self) -> None:
        self.database = Database(self.path)
        self.service = AccessService(
            self.database, self.blocked.__contains__, self.events.append, lambda: self.now
        )
        self.service.on_removed = self.disconnected.append

    def restart(self) -> None:
        self.database.close()
        self.open()

    def invite(self, *, lifetime=3600.0, max_uses=1, needs_approval=False):
        """Return the invitation, and a function that uses it for a public key."""
        invitation, link = self.service.create(
            template(), HOST.sign, lifetime=lifetime, max_uses=max_uses,
            needs_approval=needs_approval,
        )  # fmt: skip
        contents = invitations.decode(link)

        def use(key: bytes, name: str = "Bob") -> Admission:
            return self.service.redeem(contents.id, contents.token, key, name)

        return invitation, use

    def state(self, invitation) -> InvitationState:
        (entry,) = [i for i in self.service.invitations() if i.id == invitation.id]
        return entry.state(self.now)


@pytest.fixture
def host(tmp_path):
    host = Host(tmp_path / "hermit.db")
    yield host
    host.database.close()


def key() -> bytes:
    return RNS.Identity().get_public_key()


def test_single_use_invitation_works_once_also_after_a_restart(host):
    invitation, use = host.invite()
    bob, eve = key(), key()
    assert use(bob) is Admission.APPROVED
    assert host.state(invitation) is InvitationState.USED
    host.restart()
    assert use(eve) is Admission.USED
    assert host.service.admit(bob) is Admission.APPROVED
    assert host.service.admit(eve) is Admission.NOT_A_MEMBER
    # Bob asks again, because the answer was lost. That is not another use.
    assert use(bob) is Admission.APPROVED


def test_simultaneous_attempts_never_exceed_the_limit(host):
    invitation, use = host.invite(max_uses=3)
    keys, results, barrier = [key() for _ in range(12)], [], threading.Barrier(12)

    def attempt(public_key: bytes) -> None:
        barrier.wait()
        results.append(use(public_key))

    threads = [threading.Thread(target=attempt, args=(k,)) for k in keys]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(Admission.APPROVED) == 3
    assert results.count(Admission.USED) == 9
    assert len(host.service.members()) == 3
    assert host.state(invitation) is InvitationState.USED


def test_only_the_clock_of_the_host_decides_about_the_end(host):
    invitation, use = host.invite(lifetime=60.0)
    host.now += 59
    assert host.state(invitation) is InvitationState.ACTIVE
    host.now += 1
    assert use(key()) is Admission.EXPIRED
    assert host.state(invitation) is InvitationState.EXPIRED
    assert host.service.members() == []


def test_wrong_token_looks_like_an_unknown_invitation(host):
    invitation, _ = host.invite()
    token = invitations.new_token()
    assert host.service.redeem(invitation.id, token, key(), "Eve") is Admission.UNKNOWN
    assert host.service.redeem("ab" * 8, token, key(), "Eve") is Admission.UNKNOWN
    assert host.service.invitations()[0].uses == 0


def test_approval_is_required_and_the_decision_is_final(host):
    _, use = host.invite(max_uses=2, needs_approval=True)
    bob, eve = key(), key()
    assert use(bob, "Bob\u202e\n") is Admission.PENDING
    assert use(eve) is Admission.PENDING
    assert host.events[-1] == MembersChanged(2)
    assert host.service.admit(bob) is Admission.PENDING
    names = {member.display_name for member in host.service.members()}
    assert names == {"Bob"}
    host.service.approve(address_of_key(bob))
    host.service.deny(address_of_key(eve))
    host.restart()
    assert use(bob) is Admission.APPROVED
    assert use(eve) is Admission.DENIED
    with pytest.raises(ValidationError, match="already been decided"):
        host.service.approve(address_of_key(eve))


def test_revoked_invitation_stops_those_who_wait_but_not_the_members(host):
    invitation, use = host.invite(max_uses=None)
    waiting, use_waiting = host.invite(max_uses=None, needs_approval=True)
    bob, anna = key(), key()
    assert use(bob) is Admission.APPROVED
    assert use_waiting(anna) is Admission.PENDING
    host.service.revoke(invitation.id)
    host.service.revoke(waiting.id)
    assert host.state(invitation) is InvitationState.REVOKED
    assert use(key()) is Admission.REVOKED
    assert use_waiting(anna) is Admission.REVOKED
    assert host.service.admit(bob) is Admission.APPROVED


def test_removed_member_needs_another_invitation(host):
    _, use = host.invite(max_uses=None)
    bob = key()
    use(bob)
    host.service.remove(address_of_key(bob))
    assert host.disconnected == [address_of_key(bob)]
    assert host.service.admit(bob) is Admission.REMOVED
    assert use(bob) is Admission.REMOVED  # Not with the old one, although it is still valid.
    _, use_again = host.invite()
    assert use_again(bob) is Admission.APPROVED
    (member,) = host.service.members()
    assert member.state is MemberState.ACTIVE


def test_blocked_user_cannot_join(host):
    _, use = host.invite()
    eve = key()
    host.blocked.add(address_of_key(eve))
    assert use(eve) is Admission.DENIED
    assert host.service.invitations()[0].uses == 0


def test_link_can_be_copied_again_but_is_not_readable_in_the_database(host, tmp_path):
    invitation, _ = host.invite()
    link = host.service.link(invitation.id)
    contents = invitations.decode(link)
    assert contents.id == invitation.id and contents.expires_at == NOW + 3600
    host.database.close()
    stored = b"".join(file.read_bytes() for file in tmp_path.iterdir())
    for secret in (contents.token, bytes.fromhex(contents.token), link[20:60]):
        data = secret.encode() if isinstance(secret, str) else secret
        assert data not in stored
    host.open()


def test_impossible_number_of_uses_is_refused(host):
    for uses in (0, -1, 5000):
        with pytest.raises(ValidationError):
            host.invite(max_uses=uses)
    assert replace(template(), id="x").id == "x"
