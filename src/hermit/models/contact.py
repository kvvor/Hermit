"""Contact data types."""

from dataclasses import dataclass
from enum import StrEnum


class ContactState(StrEnum):
    """Local trust decision about a remote address."""

    ACCEPTED = "accepted"
    REQUEST = "request"
    IGNORED = "ignored"


@dataclass(frozen=True, slots=True)
class Contact:
    """A remote LXMF address known to this profile."""

    id: int
    lxmf_address: str
    display_name: str
    created_at: float
    updated_at: float
    state: ContactState
