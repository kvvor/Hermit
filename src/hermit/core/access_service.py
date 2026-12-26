"""Who may enter a private network that is hosted by this computer.

The host asks this service about every new connection, before a single packet of the network is
exchanged. All decisions are made here and are stored, so they are the same after a restart, and
two people who use the last use of an invitation at the same moment do not both get in.
"""

import hashlib
import hmac
import logging
import time
from collections.abc import Callable
from dataclasses import replace

from hermit.core import invitations
from hermit.core.credentials import protect
from hermit.core.errors import CredentialError, ValidationError
from hermit.core.events import Event, MembersChanged
from hermit.core.identity_service import address_of_key
from hermit.models.access import (
    Admission,
    HostedInvitation,
    Invitation,
    MemberState,
    NetworkMember,
)
from hermit.storage.access_repository import InvitationRepository, MemberRepository
from hermit.storage.database import Database
from hermit.utils import dpapi
from hermit.utils.text import clean_single_line

log = logging.getLogger(__name__)

#: Whoever has an invitation can ask at most this often for a decision of the host.
MAX_PENDING = 100
UNNAMED = "Unnamed member"
#: What a refusal means for the one who gets it.
REFUSALS = {
    Admission.UNKNOWN: "The host does not know this invitation. Ask for a new one.",
    Admission.EXPIRED: "This invitation has expired. Ask the host for a new one.",
    Admission.REVOKED: "The host has revoked this invitation. Ask for a new one.",
    Admission.USED: "This invitation was already used by somebody else. Ask for a new one.",
    Admission.DENIED: "The host has declined your request.",
    Admission.REMOVED: "The host has removed you from this network.",
    Admission.NOT_A_MEMBER: "The host does not know you. Ask for an invitation.",
}
_ENTROPY = b"hermit-invitation-link-v1:"


class AccessService:
    def __init__(
        self,
        database: Database,
        is_blocked: Callable[[str], bool],
        publish: Callable[[Event], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._db = database
        self._invitations = InvitationRepository(database)
        self._members = MemberRepository(database)
        self._is_blocked = is_blocked
        self._publish = publish
        self._now = clock
        #: Called with an address that must be disconnected now. Set by the network.
        self.on_removed: Callable[[str], None] = lambda _address: None

    # --- Invitations (called by the owner) --------------------------------------------------------

    def create(
        self,
        template: Invitation,
        sign: Callable[[bytes], bytes],
        *,
        lifetime: float | None,
        max_uses: int | None,
        needs_approval: bool,
    ) -> tuple[HostedInvitation, str]:
        """Create an individual invitation for this network, and return it with its link."""
        if max_uses is not None and not 1 <= max_uses <= 1000:
            raise ValidationError("The number of uses must be between 1 and 1000.")
        now = self._now()
        expires_at = now + lifetime if lifetime is not None else None
        contents = replace(
            template,
            id=invitations.new_id(),
            token=invitations.new_token(),
            created_at=now,
            expires_at=expires_at,
        )
        link = invitations.encode(contents, sign)
        with self._db.transaction():
            invitation = HostedInvitation(
                contents.id,
                self._invitations.next_number(),
                max_uses,
                0,
                needs_approval,
                now,
                expires_at,
            )
            self._invitations.add(
                invitation, _hash(contents.token), protect(link.encode("utf-8"), _ENTROPY)
            )
        log.info("Invitation %d created", invitation.number)
        return invitation, link

    def invitations(self) -> list[HostedInvitation]:
        return self._invitations.all()

    def link(self, invitation_id: str) -> str:
        """Return the link of an invitation again."""
        stored = self._invitations.secrets(invitation_id)
        if stored is None:
            raise ValidationError("This invitation no longer exists.")
        try:
            return dpapi.unprotect(stored[1], _ENTROPY).decode("utf-8")
        except OSError as exc:
            raise CredentialError(
                "This invitation could not be decrypted. It belongs to another Windows user or "
                "computer. Revoke it and create a new one."
            ) from exc

    def revoke(self, invitation_id: str) -> None:
        """Nobody can use the invitation any more. People who are already members stay."""
        with self._db.transaction():
            if self._invitations.revoke(invitation_id, self._now()):
                self._members.deny_pending_of(invitation_id, self._now())
                log.info("An invitation was revoked")
        self._publish(MembersChanged(self.pending_count))

    # --- Members (called by the owner) ------------------------------------------------------------

    def members(self) -> list[NetworkMember]:
        return self._members.all()

    @property
    def pending_count(self) -> int:
        return self._members.count_pending()

    def approve(self, address: str) -> None:
        self._change(address, MemberState.PENDING, MemberState.ACTIVE)

    def deny(self, address: str) -> None:
        self._change(address, MemberState.PENDING, MemberState.DENIED)

    def remove(self, address: str) -> None:
        """Take away the access and close the connection. Another invitation can restore it."""
        self._change(address, MemberState.ACTIVE, MemberState.REMOVED)
        self.on_removed(address)

    def _change(self, address: str, old: MemberState, new: MemberState) -> None:
        if not self._members.set_state(address, old, new, self._now()):
            raise ValidationError("This has already been decided. The list was updated.")
        log.info("A member is now %s", new)
        self._publish(MembersChanged(self.pending_count))

    # --- Decisions (called by the network, on any thread) -----------------------------------------

    def admit(self, public_key: bytes) -> Admission:
        """Decide about somebody who has proven the possession of this key."""
        address = address_of_key(public_key)
        member = self._members.get(address)
        if member is None or member.public_key != public_key:
            return Admission.NOT_A_MEMBER
        admission = _admission_of(member.state)
        if admission is Admission.APPROVED:
            self._members.seen(address, self._now())
        return admission

    def redeem(self, invitation_id: str, token: str, public_key: bytes, name: str) -> Admission:
        """Decide about somebody with an invitation, who has proven the possession of this key."""
        address = address_of_key(public_key)
        name = clean_single_line(name) or UNNAMED
        with self._db.transaction():
            admission, is_new = self._redeem(invitation_id, token, public_key, address, name)
        if is_new:
            log.info("An invitation was used, the answer is %s", admission)
            self._publish(MembersChanged(self.pending_count))
        elif admission.is_refusal:
            log.info("An invitation was refused: %s", admission)
        return admission

    def _redeem(
        self, invitation_id: str, token: str, public_key: bytes, address: str, name: str
    ) -> tuple[Admission, bool]:
        """Runs inside one transaction. The second value tells whether a use was added."""
        now = self._now()
        invitation, stored = self._invitations.get(invitation_id), None
        if invitation is not None:
            stored = self._invitations.secrets(invitation_id)
        if invitation is None or stored is None or not _is_equal(stored[0], _hash(token)):
            return Admission.UNKNOWN, False
        member = self._members.get(address)
        if self._invitations.is_used_by(invitation_id, address):
            # Asked again, for example after the connection was lost. This does not count twice.
            assert member is not None
            if member.state is MemberState.DENIED and invitation.revoked_at is not None:
                return Admission.REVOKED, False
            return _admission_of(member.state), False
        if invitation.revoked_at is not None:
            return Admission.REVOKED, False
        if invitation.expires_at is not None and now >= invitation.expires_at:
            return Admission.EXPIRED, False
        if member is not None and member.state is MemberState.ACTIVE:
            return Admission.APPROVED, False
        if invitation.max_uses is not None and invitation.uses >= invitation.max_uses:
            return Admission.USED, False
        if self._is_blocked(address):
            return Admission.DENIED, False
        if invitation.needs_approval and self._members.count_pending() >= MAX_PENDING:
            return Admission.DENIED, False
        self._invitations.add_use(invitation_id, address, now)
        state = MemberState.PENDING if invitation.needs_approval else MemberState.ACTIVE
        created_at = member.created_at if member is not None else now
        self._members.save(
            NetworkMember(address, public_key, name, state, invitation_id, created_at, now)
        )
        return _admission_of(state), True


def _admission_of(state: MemberState) -> Admission:
    return {
        MemberState.ACTIVE: Admission.APPROVED,
        MemberState.PENDING: Admission.PENDING,
        MemberState.DENIED: Admission.DENIED,
        MemberState.REMOVED: Admission.REMOVED,
    }[state]


def _hash(token: str) -> bytes:
    """The token is random and long, so a plain hash is enough to protect it."""
    return hashlib.sha256(token.encode("ascii", "replace")).digest()


def _is_equal(first: bytes, second: bytes) -> bool:
    return hmac.compare_digest(first, second)
