"""Expected error conditions.

Every :class:`HermitError` message is written for the user. Technical detail belongs in the
log, normally through exception chaining.
"""


class HermitError(Exception):
    """Base class for errors that can be shown to the user as they are."""

    @property
    def user_message(self) -> str:
        return str(self)


class ValidationError(HermitError):
    """User input was not acceptable."""


class InvalidAddressError(ValidationError):
    """The text is not an LXMF address."""


class DuplicateContactError(ValidationError):
    """The address already belongs to a contact."""


class OwnAddressError(ValidationError):
    """The user entered their own address."""


class ProfileInUseError(HermitError):
    """Another process already uses this data directory."""


class IdentityStoreError(HermitError):
    """The identity file cannot be used. It is never overwritten in this case."""


class CredentialError(HermitError):
    """The password of a private network is missing or cannot be decrypted."""


class StorageError(HermitError):
    """The local database could not be opened or written."""


class NetworkError(HermitError):
    """The network stack could not be started or used."""


class UpdateError(HermitError):
    """A new version could not be found, downloaded or installed."""


class UpdateConnectionError(UpdateError):
    """The connection to GitHub failed. It is worth trying again."""


class UpdateCancelledError(UpdateError):
    """The user or the end of the program has stopped it."""


class UntrustedUpdateError(UpdateError):
    """Something about an update is not signed as expected. It is never installed."""


class BlockedError(NetworkError, PermissionError):
    """The network policy of the open profile does not allow a connection.

    It is an ``OSError`` too, so that every library treats it like a failed connection.
    """
