"""Local profile data type."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Profile:
    """Public information about the local user."""

    display_name: str
    lxmf_address: str
    identity_hash: str
