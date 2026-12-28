"""Command line of HermitUpdater.exe.

Hermit starts it with ``--install <request>``. Without it, the program repairs an update that was
interrupted in its own folder. Both only ever change the folder of a complete Hermit, and only with
a package that the developer of Hermit has signed.
"""

import argparse
import json
import logging
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from hermit.core.errors import HermitError, UpdateError
from hermit.models.update import UpdateState
from hermit.updater.installer import Installer, Process, Request
from hermit.updates import processes
from hermit.updates.first_start import TOKEN
from hermit.updates.handover import clean_environment
from hermit.updates.installation import Installation
from hermit.updates.metadata import SignedReleases
from hermit.updates.package import PROGRAM
from hermit.updates.source import UpdateSource

log = logging.getLogger(__name__)

TITLE = "Hermit Updater"
NOTHING_TO_DO = (
    "This program installs new versions of Hermit. There is nothing to do.\n\nStart Hermit, and "
    "look for a new version under “Settings”, “Updates”."
)
GO_BACK = (
    "Hermit {new} was installed, but it has not confirmed yet that it works.\n\nDo you want to go "
    "back to Hermit {old}? Your messages stay as they are."
)
_MAX_LOG = 500_000
_YES = 6


class WindowsSystem:
    """Real programs."""

    @staticmethod
    def running_from(directory: Path) -> list[int]:
        return processes.running_from(directory)

    @staticmethod
    def start(program: Path, arguments: tuple[str, ...], token: str | None) -> Process:
        environment = clean_environment()
        if token is not None:
            environment[TOKEN] = token
        return subprocess.Popen(
            [program, *arguments], cwd=program.parent, env=environment, close_fds=True
        )


def read_request(file: Path) -> Request:
    """Raises ``UpdateError`` if this is not what Hermit writes."""
    try:
        values = json.loads(file.read_text("utf-8"))
        request = Request(
            Path(values["directory"]),
            Path(values["package"]),
            Path(values["metadata"]),
            str(values["version"]),
            int(values["process_id"]),
            check_arguments(values["arguments"]),
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise UpdateError("The request of Hermit is not readable.") from exc
    if not all(p.is_absolute() for p in (request.directory, request.package, request.metadata)):
        raise UpdateError("The request of Hermit is not complete.")
    return request


def check_arguments(arguments: Sequence[str]) -> tuple[str, ...]:
    """Only the options that Hermit has. They are used to start it again."""
    known = argparse.ArgumentParser(exit_on_error=False, allow_abbrev=False, add_help=False)
    known.add_argument("--data-dir")
    known.add_argument("--debug", action="store_true")
    try:
        values, unknown = known.parse_known_args(list(arguments))
    except (argparse.ArgumentError, TypeError) as exc:
        raise ValueError("options") from exc
    if unknown:
        raise ValueError("options")
    result = ["--data-dir", values.data_dir] if values.data_dir else []
    return (*result, *(["--debug"] if values.debug else []))


def install(file: Path) -> int:
    request = read_request(file)
    # Fails for every folder that does not contain Hermit.
    if not (request.directory / PROGRAM).is_file():
        raise UpdateError("There is no Hermit in this folder.")
    root = UpdateSource.load().root
    if root is None:
        raise UpdateError("This updater cannot verify any update.")
    _write_log(Installation(request.directory))
    releases = SignedReleases(request.metadata, root)
    journal = Installer(request, releases, WindowsSystem()).run()
    return 0 if journal.state is UpdateState.COMPLETED else 1


def repair(installation: Installation) -> int:
    """The user has started this program directly."""
    journal = installation.journal
    if journal is None or journal.is_finished:
        tell(NOTHING_TO_DO)
        return 0
    with installation.locked():
        _write_log(installation)
        if processes.running_from(installation.directory):
            raise UpdateError("Close all windows of Hermit first.")
        is_complete = journal.state in (UpdateState.RESTARTING, UpdateState.HEALTH_CHECK)
        if is_complete and not ask(GO_BACK.format(new=journal.new, old=journal.old)):
            return 0
        installation.undo(journal, "The last update was undone with the updater.")
    WindowsSystem.start(installation.directory / PROGRAM, journal.arguments, None)
    return 0


def _write_log(installation: Installation) -> None:
    installation.work.mkdir(exist_ok=True)
    file = installation.work / "updater.log"
    if file.exists() and file.stat().st_size > _MAX_LOG:
        file.replace(file.with_suffix(".old.log"))
    logging.basicConfig(
        filename=file,
        level=logging.INFO,
        encoding="utf-8",
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )


def tell(text: str) -> None:
    _message_box(text, 0x40)


def ask(text: str) -> bool:
    return _message_box(text, 0x04 | 0x20) == _YES


def _message_box(text: str, style: int) -> int:
    if sys.platform != "win32":
        log.info("%s", text)
        return 0
    import ctypes

    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, style)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="HermitUpdater")
    parser.add_argument("--install", metavar="REQUEST", type=Path)
    arguments = parser.parse_args(argv)
    try:
        if arguments.install is not None:
            return install(arguments.install)
        return repair(Installation(Path(sys.executable).resolve().parent))
    except HermitError as exc:
        log.error("%s", exc)
        if arguments.install is None:  # Otherwise Hermit is open and shows the problem itself.
            _message_box(exc.user_message, 0x10)
        return 2


if __name__ == "__main__":
    sys.exit(main())
