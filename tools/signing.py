"""What the commands for signing have in common: paths, passphrases and messages."""

import getpass
import os
import sys
from collections.abc import Callable
from pathlib import Path

from hermit.core.errors import HermitError
from update_repository import RepositoryProblem

ROOT = Path(__file__).resolve().parents[1]
TRUSTED_ROOT = ROOT / "src" / "hermit" / "resources" / "update" / "root.json"
KEYS = Path.home() / "Hermit-Signing-Keys"
METADATA = ROOT / "releases" / "update-metadata"

#: For the protected signing step on a build server. Never for the root key.
KEY_VARIABLE = "HERMIT_SIGNING_KEY"
PASSPHRASE_VARIABLE = "HERMIT_SIGNING_PASSPHRASE"


def ask_passphrase(what: str, *, is_new: bool = False) -> bytes:
    """Nothing that is typed appears on the screen, in a file or in the history of the shell."""
    if not sys.stdin.isatty():
        raise RepositoryProblem(f"The passphrase of the {what} has to be typed in a terminal.")
    passphrase = getpass.getpass(f"Passphrase of the {what}: ")
    if is_new and getpass.getpass("The same passphrase again: ") != passphrase:
        raise RepositoryProblem("The two passphrases are different.")
    return passphrase.encode()


def trusted_root() -> bytes:
    if not TRUSTED_ROOT.is_file():
        raise RepositoryProblem(
            f"{TRUSTED_ROOT} is missing. Create the signing keys first, see docs/SIGNING.md."
        )
    return TRUSTED_ROOT.read_bytes()


def outside_of_the_project(folder: Path) -> Path:
    """Keys in the project folder would sooner or later be published by accident."""
    folder = folder.expanduser().resolve()
    if folder == ROOT or ROOT in folder.parents:
        raise RepositoryProblem("Keep the keys outside of the project folder.")
    return folder


def run(action: Callable[[], None]) -> int:
    try:
        action()
    except (RepositoryProblem, HermitError, OSError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 1
    return 0


def variable(name: str) -> str | None:
    return os.environ.get(name) or None
