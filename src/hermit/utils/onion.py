"""The form of onion addresses, version 3."""

import base64
import hashlib
import re

_ADDRESS = re.compile(r"[a-z2-7]{56}\.onion")
_VERSION = 3


def is_onion_address(text: str) -> bool:
    """Check the form, the version and the checksum of an address of version 3."""
    if not _ADDRESS.fullmatch(text):
        return False
    data = base64.b32decode(text.removesuffix(".onion").upper())
    key, checksum, version = data[:32], data[32:34], data[34]
    expected = hashlib.sha3_256(b".onion checksum" + key + bytes([_VERSION])).digest()[:2]
    return version == _VERSION and checksum == expected
