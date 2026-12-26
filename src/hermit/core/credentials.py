"""Secrets of network profiles.

They are encrypted with the Windows Data Protection API before they reach the database, and they
are never written anywhere else. Hermit hands a network password to Reticulum in memory instead of
through its configuration file, and an onion key to Tor over the authenticated control connection.
"""

import logging
import secrets
import time
from enum import StrEnum

from hermit.core.errors import CredentialError
from hermit.storage.profile_registry import CredentialRepository
from hermit.utils import dpapi

log = logging.getLogger(__name__)

_DPAPI = "dpapi"
_ENTROPY = {
    "password": b"hermit-network-password-v1:",
    "onion_key": b"hermit-onion-key-v1:",
    "invitation": b"hermit-invitation-v1:",
}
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


class SecretKind(StrEnum):
    PASSWORD = "password"
    #: Private key of the onion service of a hosted network.
    ONION_KEY = "onion_key"
    #: The invitation that a new profile was created with, until the host has accepted it.
    INVITATION = "invitation"


class CredentialStore:
    def __init__(self, repository: CredentialRepository) -> None:
        self._repository = repository

    # --- Network passwords ------------------------------------------------------------------------

    def save(self, profile_id: str, password: str) -> None:
        self.save_secret(profile_id, SecretKind.PASSWORD, password)

    def load(self, profile_id: str) -> str:
        try:
            password = self.load_secret(profile_id, SecretKind.PASSWORD)
        except CredentialError as exc:
            raise CredentialError(
                "The password of this private network could not be decrypted. It belongs to "
                "another Windows user or computer. Enter it again in the network settings."
            ) from exc
        if password is None:
            raise CredentialError(
                "The password of this private network is not stored on this computer. "
                "Enter it in the network settings."
            )
        return password

    def exists(self, profile_id: str) -> bool:
        return self._repository.get(profile_id, SecretKind.PASSWORD) is not None

    def delete_all(self, profile_id: str) -> None:
        self._repository.remove_all(profile_id)

    # --- All kinds --------------------------------------------------------------------------------

    def save_secret(self, profile_id: str, kind: SecretKind, text: str) -> None:
        data = protect(text.encode("utf-8"), _ENTROPY[kind] + profile_id.encode("ascii"))
        self._repository.set(profile_id, kind, _DPAPI, data, time.time())

    def load_secret(self, profile_id: str, kind: SecretKind) -> str | None:
        """Return the secret, or ``None`` if there is none. Raises ``CredentialError``."""
        stored = self._repository.get(profile_id, kind)
        if stored is None:
            return None
        protection, data = stored
        try:
            if protection != _DPAPI:
                raise ValueError("unknown protection")
            entropy = _ENTROPY[kind] + profile_id.encode("ascii")
            return dpapi.unprotect(data, entropy).decode("utf-8")
        except (OSError, ValueError) as exc:
            log.error("A secret (%s) could not be decrypted (%s)", kind, type(exc).__name__)
            raise CredentialError(
                "A stored key of this private network could not be decrypted. It belongs to "
                "another Windows user or computer."
            ) from exc

    def delete_secret(self, profile_id: str, kind: SecretKind) -> None:
        self._repository.remove(profile_id, kind)


def protect(data: bytes, entropy: bytes) -> bytes:
    """Encrypt data for the current Windows user, or raise ``CredentialError``."""
    if not dpapi.AVAILABLE:
        raise CredentialError(
            "Network passwords can only be stored on Windows in this version of Hermit."
        )
    try:
        return dpapi.protect(data, entropy)
    except OSError as exc:
        log.error("A secret could not be encrypted (%s)", type(exc).__name__)
        raise CredentialError("Windows could not protect the network password.") from exc
