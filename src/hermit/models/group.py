"""Group data types."""

from dataclasses import dataclass
from enum import StrEnum

_PREFIX = "group:"


class GroupState(StrEnum):
    """The relation of this profile to a group."""

    #: An invitation that the user has not answered yet.
    INVITED = "invited"
    #: Accepted. The owner has not confirmed the membership yet.
    JOINING = "joining"
    ACTIVE = "active"
    LEFT = "left"
    REMOVED = "removed"
    CLOSED = "closed"


class MemberRole(StrEnum):
    OWNER = "owner"
    MEMBER = "member"


class MemberState(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    DECLINED = "declined"
    #: The invitation could not be delivered for a long time.
    EXPIRED = "expired"
    #: The program of the invited user does not know groups.
    UNSUPPORTED = "unsupported"
    LEFT = "left"
    REMOVED = "removed"


@dataclass(frozen=True, slots=True)
class Group:
    """A group as this profile knows it. Only the owner can change its name and members."""

    id: str
    name: str
    owner_address: str
    state: GroupState
    #: Number of the newest membership that the owner has confirmed to this profile.
    revision: int
    #: The newest number that anybody has mentioned.
    latest_revision: int
    invitation_id: str | None
    member_count: int
    created_at: float
    updated_at: float

    @property
    def conversation(self) -> str:
        return conversation_of(self.id)

    @property
    def is_uncertain(self) -> bool:
        """There may be a newer list of members than the one that is known here."""
        return self.latest_revision > self.revision


@dataclass(frozen=True, slots=True)
class GroupMember:
    group_id: str
    address: str
    #: Chosen by the member. It proves nothing.
    display_name: str
    role: MemberRole
    state: MemberState
    invitation_id: str | None
    #: Membership in which the member was added. It tells two periods of membership apart.
    added_revision: int | None


def conversation_of(group_id: str) -> str:
    """The value of ``peer_address`` for messages of a group."""
    return _PREFIX + group_id


def group_id_of(conversation: str) -> str | None:
    """Return ``None`` if the conversation is not a group."""
    return conversation.removeprefix(_PREFIX) if conversation.startswith(_PREFIX) else None
