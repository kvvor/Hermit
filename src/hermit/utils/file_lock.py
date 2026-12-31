"""A lock of the operating system on an open file. It ends together with the process."""

import sys
from typing import IO

if sys.platform == "win32":
    import msvcrt

    def lock(file: IO[bytes]) -> None:
        """Raises ``OSError`` if another process has locked the file."""
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)

    def unlock(file: IO[bytes]) -> None:
        """Windows does it when the file is closed. No other process shares the open file."""

else:
    import fcntl

    def lock(file: IO[bytes]) -> None:
        """Raises ``OSError`` if another process has locked the file."""
        fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def unlock(file: IO[bytes]) -> None:
        """Closing the file is not enough. RNS calculates in copies of this process, which share the
        open file, and the lock would last until the last of them has ended."""
        fcntl.flock(file.fileno(), fcntl.LOCK_UN)
