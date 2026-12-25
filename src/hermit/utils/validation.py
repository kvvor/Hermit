"""Validation and clean-up of user and remote input."""

import ipaddress
import math
import re
import unicodedata

import RNS

from hermit.core.errors import InvalidAddressError, ValidationError

ADDRESS_BYTES = RNS.Reticulum.TRUNCATED_HASHLENGTH // 8
ADDRESS_HEX_LENGTH = ADDRESS_BYTES * 2

MAX_NAME_LENGTH = 64
#: Limit for one outgoing message, in UTF-8 bytes.
MAX_OUTGOING_BYTES = 32 * 1024
#: Longer incoming texts are cut off before they are stored.
MAX_INCOMING_CHARS = 64 * 1024

_HOSTNAME_LABEL = re.compile(r"(?!-)[A-Za-z0-9_-]{1,63}(?<!-)")


def normalize_address(text: str) -> str:
    """Return the canonical form of an LXMF address: lower-case hex without separators.

    Accepts plain hexadecimal as well as the ``<…>`` and ``aa:bb:…`` forms printed by
    Reticulum tools, and groups separated by spaces or dashes.
    """
    value = text.strip()
    if value.startswith("<") and value.endswith(">"):
        value = value[1:-1]
    value = re.sub(r"[\s:-]", "", value).lower()

    if not value:
        raise InvalidAddressError("Enter an LXMF address.")
    if not re.fullmatch(r"[0-9a-f]+", value):
        raise InvalidAddressError(
            "An LXMF address may only contain the digits 0–9 and the letters a–f."
        )
    if len(value) != ADDRESS_HEX_LENGTH:
        raise InvalidAddressError(
            f"An LXMF address has {ADDRESS_HEX_LENGTH} hexadecimal characters. "
            f"This one has {len(value)}."
        )
    return value


def format_address(address: str) -> str:
    """Group an address for reading. Copy buttons use the canonical form instead."""
    return " ".join(address[i : i + 8] for i in range(0, len(address), 8))


def short_address(address: str) -> str:
    return f"{address[:6]}…{address[-4:]}"


def clean_single_line(text: str, limit: int = MAX_NAME_LENGTH) -> str:
    """Collapse whitespace and drop control and direction-override characters."""
    # Joiners stay because emoji and some scripts need them.
    kept = (
        " " if ch.isspace() else ch
        for ch in text
        if ch.isspace()
        or ch in "\u200c\u200d"
        or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn")
    )
    return re.sub(r" +", " ", "".join(kept)).strip()[:limit].strip()


def validate_name(text: str) -> str:
    name = clean_single_line(text, limit=MAX_NAME_LENGTH + 1)
    if not name:
        raise ValidationError("Enter a name.")
    if len(name) > MAX_NAME_LENGTH:
        raise ValidationError(f"A name can have at most {MAX_NAME_LENGTH} characters.")
    return name


def validate_message_text(text: str) -> str:
    """Return the text to send, or raise if it is empty or too long."""
    value = text.replace("\r\n", "\n").replace("\x00", "").strip()
    if not value:
        raise ValidationError("An empty message cannot be sent.")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ValidationError("The message contains characters that cannot be sent.") from exc
    if size > MAX_OUTGOING_BYTES:
        raise ValidationError(
            f"The message is too long ({size // 1024 + 1} KB). "
            f"The limit is {MAX_OUTGOING_BYTES // 1024} KB."
        )
    return value


def validate_host(text: str) -> str:
    """Accept a hostname, an IPv4 address or an IPv6 address."""
    host = text.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host:
        raise ValidationError("Enter the hostname or IP address of the TCP endpoint.")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    message = "The hostname is not valid. Enter only the name or IP address, without a port."
    # An all-numeric name such as 999.1.1.1 is a mistyped IPv4 address, not a hostname.
    if re.fullmatch(r"[0-9.]+", host):
        raise ValidationError("The IP address is not valid.")
    try:
        ascii_host = host.rstrip(".").encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValidationError(message) from exc
    labels = ascii_host.split(".")
    if len(ascii_host) > 253 or not all(_HOSTNAME_LABEL.fullmatch(label) for label in labels):
        raise ValidationError(message)
    return ascii_host


def validate_port(value: str | int) -> int:
    try:
        port = int(str(value).strip())
    except ValueError as exc:
        raise ValidationError("The TCP port must be a number.") from exc
    if not 1 <= port <= 65535:
        raise ValidationError("The TCP port must be between 1 and 65535.")
    return port


def plausible_timestamp(value: object) -> float | None:
    """Return a remote timestamp only if it can be shown as a date."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    # 2000-01-01 to 2100-01-01
    if not math.isfinite(value) or not 946_684_800 <= value <= 4_102_444_800:
        return None
    return float(value)
