"""A stand-in for the data protection of Windows, for tests on other systems.

Hermit only stores passwords on Windows. The services around them are the same on every system,
so their tests get a protection that behaves like the one of Windows: the processes of one user,
here of one test run, can read the data, and nobody else can. Whether Windows itself does that is
tested on Windows. Hermit contains nothing of this and has no way to switch it on.
"""

import base64
import hashlib
import os
from collections.abc import Callable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from hermit.utils import dpapi

#: The programs that a test starts get the key of the test run with their environment.
_VARIABLE = "HERMIT_TEST_RUN_KEY"
if not dpapi.AVAILABLE:
    os.environ.setdefault(_VARIABLE, base64.b64encode(os.urandom(32)).decode("ascii"))


def install(replace: Callable[[object, str, object], None] = setattr) -> None:
    """Use the stand-in in this process. Changes nothing where the real protection exists."""
    if dpapi.AVAILABLE:
        return
    cipher = AESGCM(base64.b64decode(os.environ[_VARIABLE]))

    def protect(data: bytes, entropy: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + cipher.encrypt(nonce, data, hashlib.sha256(entropy).digest())

    def unprotect(data: bytes, entropy: bytes) -> bytes:
        try:
            return cipher.decrypt(data[:12], data[12:], hashlib.sha256(entropy).digest())
        except (InvalidTag, ValueError) as exc:
            raise OSError("not protected by this user") from exc

    replace(dpapi, "AVAILABLE", True)
    replace(dpapi, "protect", protect)
    replace(dpapi, "unprotect", unprotect)
