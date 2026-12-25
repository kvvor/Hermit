"""Passwords of private networks.

They are encrypted with the Windows Data Protection API before they reach the database, and they
are never written anywhere else: Hermit hands them to Reticulum in memory instead of through its
configuration file.
"""

import logging
import secrets
import time

from hermit.core.errors import CredentialError
from hermit.storage.profile_registry import CredentialRepository
from hermit.utils import dpapi

log = logging.getLogger(__name__)

_DPAPI = "dpapi"
_ENTROPY = b"hermit-network-password-v1:"
#: Without characters that look alike, because passwords are sometimes read out or copied by hand.
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_GROUPS, _GROUP_LENGTH = 5, 5


def generate_password() -> str:
    """Return a random password with about 124 bits, such as ``k7m2p-x9qrt-…``."""
    return "-".join(
        "".join(secrets.choice(_ALPHABET) for _ in range(_GROUP_LENGTH)) for _ in range(_GROUPS)
    )


def generate_network_id() -> str:
    """Return a random identifier that says nothing about the name of the network."""
    return secrets.token_hex(8)


class CredentialStore:
    def __init__(self, repository: CredentialRepository) -> None:
        self._repository = repository

    def save(self, profile_id: str, password: str) -> None:
        if not dpapi.AVAILABLE:
            raise CredentialError(
                "Network passwords can only be stored on Windows in this version of Hermit."
            )
        try:
            data = dpapi.protect(password.encode("utf-8"), _entropy(profile_id))
        except OSError as exc:
            log.error("A network password could not be encrypted (%s)", type(exc).__name__)
            raise CredentialError("Windows could not protect the network password.") from exc
        self._repository.set(profile_id, _DPAPI, data, time.time())

    def load(self, profile_id: str) -> str:
        stored = self._repository.get(profile_id)
        if stored is None:
            raise CredentialError(
                "The password of this private network is not stored on this computer. "
                "Enter it in the network settings."
            )
        protection, data = stored
        try:
            if protection != _DPAPI:
                raise ValueError("unknown protection")
            return dpapi.unprotect(data, _entropy(profile_id)).decode("utf-8")
        except (OSError, ValueError) as exc:
            log.error("A network password could not be decrypted (%s)", type(exc).__name__)
            raise CredentialError(
                "The password of this private network could not be decrypted. It belongs to "
                "another Windows user or computer. Enter it again in the network settings."
            ) from exc

    def exists(self, profile_id: str) -> bool:
        return self._repository.get(profile_id) is not None

    def delete(self, profile_id: str) -> None:
        self._repository.remove(profile_id)


def _entropy(profile_id: str) -> bytes:
    return _ENTROPY + profile_id.encode("ascii")
