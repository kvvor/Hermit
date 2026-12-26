"""The format of invitation links. It is described in docs/INVITATIONS.md.

A link contains everything that is needed to reach a private network, and is signed by its
creator. For a network that only lets in members it also contains a random token, but not the
password of the network: the host hands that out after it has accepted the token.

Links are secrets. They are never logged, and reading one never opens a connection.
"""

import base64
import binascii
import json
import math
import re
import secrets
from collections.abc import Callable

from hermit.core.errors import ValidationError
from hermit.core.identity_service import is_signed_by
from hermit.models.access import Invitation
from hermit.models.network_profile import AccessMode, Transport, is_onion_name
from hermit.utils.onion import is_onion_address
from hermit.utils.text import clean_single_line
from hermit.utils.validation import (
    validate_host,
    validate_network_id,
    validate_network_password,
    validate_port,
)

PREFIX = "hermit://join/"
FORMAT_VERSION = 1
MAX_LINK_LENGTH = 2048

_SIGNATURE_BYTES = 64
_CONTEXT = b"hermit-invitation-v1:"
_ID_BYTES, _TOKEN_BYTES = 8, 16
_KEY_HEX_LENGTH = 128

NO_INVITATION = "This is not a Hermit invitation. It must begin with “hermit://join/”."
DAMAGED = "This invitation is damaged or incomplete. Copy the whole link again."
TOO_NEW = "This invitation was created by a newer version of Hermit. Update Hermit to use it."
FORGED = "The signature of this invitation is not valid. Do not use it, and ask for a new one."
EXPIRED = "This invitation has expired. Ask for a new one."


def new_id() -> str:
    return secrets.token_hex(_ID_BYTES)


def new_token() -> str:
    return secrets.token_hex(_TOKEN_BYTES)


def encode(invitation: Invitation, sign: Callable[[bytes], bytes]) -> str:
    """Return the link. ``sign`` uses the identity whose key is in the invitation."""
    fields = {
        "n": invitation.network_id,
        "l": invitation.network_name,
        "a": invitation.access,
        "r": invitation.transport,
        "k": _short(invitation.host_key),
        "c": int(invitation.created_at),
        "h": invitation.host,
        "p": invitation.port,
        "e": int(invitation.expires_at) if invitation.expires_at is not None else None,
        "i": _short(invitation.id),
        "t": _short(invitation.token),
        "s": invitation.password,
    }
    used = {key: value for key, value in fields.items() if value}
    document = json.dumps(used, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    signed = bytes([FORMAT_VERSION]) + document
    data = signed + sign(_CONTEXT + signed)
    return PREFIX + base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def decode(text: str) -> Invitation:
    """Check a link completely and return its contents. Raises ``ValidationError``."""
    link = re.sub(r"\s", "", text[: 2 * MAX_LINK_LENGTH])  # Mail programs break long lines.
    if not link.lower().startswith(PREFIX):
        raise ValidationError(NO_INVITATION)
    if len(link) > MAX_LINK_LENGTH:
        raise ValidationError(DAMAGED)
    data = _bytes_of(link[len(PREFIX) :].rstrip("/"))
    if len(data) <= _SIGNATURE_BYTES + 1:
        raise ValidationError(DAMAGED)
    if data[0] != FORMAT_VERSION:
        raise ValidationError(TOO_NEW if data[0] > FORMAT_VERSION else DAMAGED)
    signed, signature = data[:-_SIGNATURE_BYTES], data[-_SIGNATURE_BYTES:]
    try:
        values = json.loads(signed[1:].decode("utf-8"))
        if not isinstance(values, dict):
            raise TypeError("not an object")
        invitation = _parse(values)
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ValidationError(DAMAGED) from exc
    if not is_signed_by(bytes.fromhex(invitation.host_key), signature, _CONTEXT + signed):
        raise ValidationError(FORGED)
    return invitation


def _parse(values: dict) -> Invitation:
    """Check every value. A ``ValidationError`` about one of them keeps its own text."""
    network_name = clean_single_line(_string(values, "l"))
    if not network_name:
        raise ValueError("no name")
    access, transport = AccessMode(_string(values, "a")), Transport(_string(values, "r"))
    host, port = _string(values, "h", ""), 0
    if host:
        host, port = validate_host(host), validate_port(_number(values, "p"))
        if is_onion_name(host) and not is_onion_address(host):
            raise ValidationError("The onion address in this invitation is not valid.")
        if is_onion_name(host) and transport is not Transport.TOR:
            raise ValueError("an onion address without Tor")
    elif transport is Transport.TOR or access is AccessMode.MEMBERS:
        raise ValueError("no host")
    identifier, token, password = "", "", ""
    if access is AccessMode.MEMBERS:
        identifier = _hex(values, "i", _ID_BYTES * 2)
        token = _hex(values, "t", _TOKEN_BYTES * 2)
    else:
        password = validate_network_password(_string(values, "s"), is_new=False)
    return Invitation(
        network_id=validate_network_id(_string(values, "n")),
        network_name=network_name,
        access=access,
        transport=transport,
        host_key=_hex(values, "k", _KEY_HEX_LENGTH),
        created_at=float(_number(values, "c")),
        host=host,
        port=port,
        expires_at=float(_number(values, "e")) if "e" in values else None,
        id=identifier,
        token=token,
        password=password,
    )


def _string(values: dict, key: str, default: str | None = None) -> str:
    value = values.get(key, default)
    if not isinstance(value, str) or len(value) > 512:
        raise TypeError(key)
    return value


def _number(values: dict, key: str) -> int:
    value = values[key]
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 2**40:
        raise TypeError(key)
    return value


def _hex(values: dict, key: str, length: int) -> str:
    value = _bytes_of(_string(values, key)).hex()
    if len(value) != length:
        raise ValueError(key)
    return value


def _short(hexadecimal: str) -> str:
    return base64.urlsafe_b64encode(bytes.fromhex(hexadecimal)).decode("ascii").rstrip("=")


def _bytes_of(text: str) -> bytes:
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationError(DAMAGED) from exc


def is_expired(invitation: Invitation, now: float) -> bool:
    """A first look for the user. Only the host really decides, with its own clock."""
    return invitation.expires_at is not None and now >= invitation.expires_at


def hours_left(expires_at: float, now: float) -> int:
    return max(0, math.ceil((expires_at - now) / 3600))
