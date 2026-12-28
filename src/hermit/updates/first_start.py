"""What Hermit does at its start because of an update.

This runs before anything else is loaded, so it must stay small.
"""

import logging
import os
from dataclasses import replace

from hermit import __version__
from hermit.core.errors import HermitError, UpdateError
from hermit.models.update import UpdateState
from hermit.updates.installation import Installation, Journal
from hermit.utils.json_file import write_json

log = logging.getLogger(__name__)

#: The helper gives the new version a random text, so that it recognizes the answer. It is in the
#: environment, because the command line of a program is visible to others.
TOKEN = "HERMIT_UPDATE_TOKEN"

IN_PROGRESS = "An update of Hermit is being installed. Hermit starts by itself in a moment."
INTERRUPTED = "The last update was interrupted. The previous version was not changed."


class UpdateInProgressError(UpdateError):
    """This copy of Hermit is being replaced at the moment."""

    def __init__(self) -> None:
        super().__init__(IN_PROGRESS)


class FirstStart:
    """Tells the helper whether this version works."""

    def __init__(self, installation: Installation | None, token: str | None = None) -> None:
        self._installation, self._token = installation, token
        #: This is the first start of a new version.
        self.is_first = token is not None

    @classmethod
    def begin(cls, installation: Installation | None = None) -> "FirstStart":
        """Look at the journal, and repair an update that was interrupted.

        Raises ``UpdateInProgressError`` if the helper is working at the moment.
        """
        token = os.environ.pop(TOKEN, None)  # Other programs do not have to know it.
        installation = installation or Installation.current()
        journal = installation.journal if installation is not None else None
        if installation is None or journal is None:
            return cls(None)
        if token is None and not journal.is_finished:
            if installation.is_locked:
                raise UpdateInProgressError
            _repair(installation, journal)
        return cls(installation, token)

    @property
    def is_watched(self) -> bool:
        """The helper waits for an answer, so nobody should be asked anything now."""
        return self._token is not None

    @property
    def journal(self) -> Journal | None:
        return self._installation.journal if self._installation is not None else None

    @property
    def went_back_at(self) -> float | None:
        """When the update began that was undone after the new version had been started."""
        journal = self.journal
        if (
            journal is None
            or journal.state is not UpdateState.FAILED
            or not journal.was_started
            or journal.is_acknowledged
        ):
            return None
        return journal.started_at

    @property
    def problem(self) -> str | None:
        """Why the last update was not installed, until the user has seen it."""
        journal = self.journal
        if journal is None or journal.state is not UpdateState.FAILED or journal.is_acknowledged:
            return None
        return journal.error

    def succeeded(self) -> None:
        """The data were opened, all services run, and the window exists."""
        journal = self.journal
        if self._installation is None or journal is None:
            return
        if self._token is not None:
            self._answer(None)
        elif not journal.is_finished:
            # The helper is gone, for example because the computer was switched off.
            self._installation.write(replace(journal, state=UpdateState.COMPLETED))

    def failed(self, error: str) -> None:
        if self._token is not None:
            self._answer(error)

    def acknowledge(self) -> None:
        journal = self.journal
        if self._installation is not None and journal is not None and journal.is_finished:
            self._installation.write(replace(journal, is_acknowledged=True))

    def _answer(self, error: str | None) -> None:
        assert self._installation is not None
        values = {"token": self._token, "version": __version__, "error": error}
        self._token = None
        try:
            write_json(self._installation.confirmation, values)
        except OSError as exc:
            log.error("The helper could not be told about the start: %s", exc.strerror)


def _repair(installation: Installation, journal: Journal) -> None:
    """The helper has not finished its work, and does not run any more."""
    try:
        with installation.locked():
            if __version__ == journal.new:
                return  # Everything is in place. It counts as installed after a good start.
            log.warning("An interrupted update is undone")
            if journal.state in (UpdateState.PREPARING, UpdateState.WAITING):
                installation.empty_staged()
                failed = replace(journal, state=UpdateState.FAILED, error=INTERRUPTED)
                installation.write(failed)
            else:
                installation.undo(journal, INTERRUPTED)
    except HermitError as exc:
        # The old program is running, so it is usable. The journal stays for the next attempt.
        log.error("The interrupted update could not be undone: %s", type(exc).__name__)
