"""Invitations to a private network, and the people that its host lets in."""

from dataclasses import dataclass, field
from enum import StrEnum

from hermit.models.network_profile import AccessMode, Transport


class Admission(StrEnum):
    """The answer of a host to somebody who wants to take part."""

    APPROVED = "approved"
    #: The host has to decide. The use of the invitation is already reserved.
    PENDING = "pending"
    #: The invitation does not exist, or the token is wrong. Both look the same from outside.
    UNKNOWN = "unknown"
    EXPIRED = "expired"
    REVOKED = "revoked"
    USED = "used"
    DENIED = "denied"
    REMOVED = "removed"
    #: This identity has never joined.
    NOT_A_MEMBER = "not_a_member"

    @property
    def is_refusal(self) -> bool:
        return self not in (Admission.APPROVED, Admission.PENDING)


#: What the answers mean for the person who has asked.
REFUSALS = {
    Admission.UNKNOWN: "The host does not know this invitation. Ask for a new one.",
    Admission.EXPIRED: "This invitation has expired. Ask the host for a new one.",
    Admission.REVOKED: "The host has revoked this invitation. Ask for a new one.",
    Admission.USED: "This invitation was already used by somebody else. Ask for a new one.",
    Admission.DENIED: "The host has declined your request.",
    Admission.REMOVED: "The host has removed you from this network.",
    Admission.NOT_A_MEMBER: "The host does not know you. Ask for an invitation.",
}


class InvitationState(StrEnum):
    ACTIVE = "active"
    USED = "used"
    EXPIRED = "expired"
    REVOKED = "revoked"


class MemberState(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    DENIED = "denied"
    REMOVED = "removed"


@dataclass(frozen=True, slots=True)
class HostedInvitation:
    """An invitation as its host remembers it. The token is only known as a hash."""

    id: str
    number: int
    max_uses: int | None
    uses: int
    needs_approval: bool
    created_at: float
    expires_at: float | None = None
    revoked_at: float | None = None

    def state(self, now: float) -> InvitationState:
        if self.revoked_at is not None:
            return InvitationState.REVOKED
        if self.max_uses is not None and self.uses >= self.max_uses:
            return InvitationState.USED
        if self.expires_at is not None and now >= self.expires_at:
            return InvitationState.EXPIRED
        return InvitationState.ACTIVE


@dataclass(frozen=True, slots=True)
class NetworkMember:
    address: str
    public_key: bytes
    #: Chosen by the member. The key is verified, the name is not.
    display_name: str
    state: MemberState
    invitation_id: str | None
    created_at: float
    updated_at: float
    #: When the host let this member in the last time.
    last_seen_at: float | None = None


@dataclass(frozen=True, slots=True)
class Invitation:
    """The contents of an invitation link."""

    network_id: str
    network_name: str
    access: AccessMode
    transport: Transport
    #: Hex form of the public key of the host. Its signature was checked.
    host_key: str
    created_at: float
    #: Empty for a network on the same local network.
    host: str = ""
    port: int = 0
    expires_at: float | None = None
    #: The two parts of an individual invitation.
    id: str = ""
    token: str = field(default="", repr=False)
    #: Only in networks that everybody with the password can enter.
    password: str = field(default="", repr=False)


class JoinState(StrEnum):
    """Progress of a profile that was created with an invitation."""

    NOT_USED = "not_used"
    CONNECTING = "connecting"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    REFUSED = "refused"


@dataclass(frozen=True, slots=True)
class JoinStatus:
    state: JoinState = JoinState.NOT_USED
    refusal: Admission | None = None
    #: Why the host could not be asked yet.
    problem: str | None = None
