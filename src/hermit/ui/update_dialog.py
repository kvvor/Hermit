"""The dialog of a new version, from the first look to the installation, and the history."""

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from hermit import DISPLAY_VERSION
from hermit.core.update_service import UpdateService
from hermit.models.network_profile import Transport
from hermit.models.update import SignedRelease, UpdateState, UpdateStatus
from hermit.ui import icons, strings
from hermit.ui.components.forms import Section
from hermit.ui.components.release_notes import ReleaseNotes
from hermit.ui.components.two_line_delegate import DETAIL_ROLE, TwoLineDelegate
from hermit.ui.components.widgets import LogoLabel, label, push_button
from hermit.ui.dialogs import BaseDialog
from hermit.ui.formatting import iso_day
from hermit.ui.theme import COLORS

_RUNNING = (UpdateState.PREPARING, UpdateState.WAITING)


class UpdateDialog(BaseDialog):
    """Shows the state of the update service, and passes on what the user wants."""

    def __init__(
        self,
        parent: QWidget | None,
        service: UpdateService,
        unfinished: Callable[[], int] = lambda: 0,
    ) -> None:
        super().__init__(parent, strings.UPDATE_AVAILABLE, 480)
        self._service = service
        #: How many messages the restart would interrupt.
        self._unfinished = unfinished
        self._release: SignedRelease | None = None
        self._state: UpdateState | None = None

        self.intro = label(strings.UPDATE_INTRO, "secondary", wrap=True)
        top = QHBoxLayout()
        top.setSpacing(16)
        top.addWidget(LogoLabel(56))
        self._values = QGridLayout()
        self._values.setHorizontalSpacing(20)
        self._values.setVerticalSpacing(3)
        self._values.setColumnStretch(1, 1)
        self.current = self._add_value(strings.CURRENT_VERSION)
        self.version = self._add_value(strings.NEW_VERSION)
        self.package_size = self._add_value(strings.DOWNLOAD_SIZE)
        self.channel = self._add_value(strings.CHANNEL)
        self.current.setText(DISPLAY_VERSION)
        top.addLayout(self._values, 1)

        self.notes_section = Section(strings.WHATS_NEW)
        self.notes = ReleaseNotes()
        self.notes.setFixedHeight(150)
        self.full_notes_button = push_button(strings.FULL_NOTES, "link")
        self.full_notes_button.clicked.connect(self._show_history)
        links = QHBoxLayout()
        links.addWidget(self.full_notes_button)
        links.addStretch(1)
        self.skip_button = push_button(strings.SKIP_VERSION, "link")
        self.skip_button.clicked.connect(self._skip)
        links.addWidget(self.skip_button)
        self.notes_section.body.addWidget(self.notes)
        self.notes_section.body.addLayout(links)

        self.progress_section = Section()
        self.bar = QProgressBar(textVisible=False)
        self.bar.setAccessibleName(strings.UPDATE_DOWNLOADING)
        self.amount = label(role="secondary")
        self.speed = label(role="small")
        numbers = QHBoxLayout()
        numbers.addWidget(self.amount, 1)
        numbers.addWidget(self.speed)
        self.progress_section.body.addWidget(self.bar)
        self.progress_section.body.addLayout(numbers)

        self.checks_section = Section()
        self.checks_section.body.setSpacing(4)
        self.checks = {
            check: self._add_check(text) for check, text in strings.UPDATE_CHECKS.items()
        }

        self.error = label(role="error", wrap=True)
        self.hint = label(role="small", wrap=True)

        self.primary_button = push_button(strings.UPDATE_NOW, "primary")
        self.primary_button.clicked.connect(self._continue)
        self.later_button = push_button(strings.REMIND_LATER)
        self.later_button.clicked.connect(self._put_off)

        self.body.addLayout(top)
        self.body.addSpacing(8)
        self.body.addWidget(self.intro)
        for widget in (self.notes_section, self.progress_section, self.checks_section):
            self.body.addWidget(widget)
        self.body.addWidget(self.error)
        self.body.addWidget(self.hint)
        self.add_buttons(self.primary_button, self.later_button)
        self.cancel_button.hide()  # Escape closes the dialog, and the frame has a button.
        self.set_status(service.status)
        self.primary_button.setFocus()

    def _add_value(self, name: str):
        number = self._values.rowCount()
        value = label(selectable=True)
        self._values.addWidget(label(name, "secondary"), number, 0)
        self._values.addWidget(value, number, 1)
        return value

    def _add_check(self, text: str) -> QWidget:
        line = QWidget(self.checks_section)
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        mark = label()
        icon = icons.icon("verified", 16, COLORS.accent_bright)
        mark.setPixmap(icon.pixmap(QSize(16, 16), self.devicePixelRatioF()))
        row.addWidget(mark)
        row.addWidget(label(text), 1)
        self.checks_section.body.addWidget(line)
        return line

    # --- State ------------------------------------------------------------------------------------

    def set_status(self, status: UpdateStatus) -> None:
        """Called for every change, so only the numbers change while something is transferred."""
        release, state = status.release, status.state
        if release is None:
            self.close()  # It was skipped, or another channel was chosen.
            return
        if release != self._release:
            self._show_release(release)
        self._show_progress(status)
        if state is self._state and self.error.text() == (status.error or ""):
            return
        self._state = state
        self.heading.setText(strings.update_headline(status))
        self.setWindowTitle(strings.update_headline(status))
        is_open = state in (UpdateState.AVAILABLE, UpdateState.IDLE, UpdateState.CHECKING)
        self.intro.setVisible(is_open)
        self.notes_section.setVisible(is_open)
        self.progress_section.setVisible(
            state in (UpdateState.DOWNLOADING, UpdateState.VERIFYING, *_RUNNING)
        )
        for check, line in self.checks.items():
            line.setVisible(check in status.checks)
        self.checks_section.setVisible(bool(status.checks))
        self.error.setText(status.error or "")
        self.error.setVisible(bool(status.error))
        self._show_buttons(status, is_open)
        if self.isVisible():
            self.fit_height()

    def _show_release(self, release: SignedRelease) -> None:
        self._release = release
        self.version.setText(release.version)
        self.package_size.setText(strings.megabytes(release.size))
        self.channel.setText(strings.CHANNELS[release.channel])
        self.notes.show_notes(release.notes)

    def _show_progress(self, status: UpdateStatus) -> None:
        progress = status.progress
        if status.state is UpdateState.DOWNLOADING and progress is not None:
            self.bar.setRange(0, 1000)
            self.bar.setValue(1000 * progress.done // progress.total)
            self.amount.setText(strings.download_text(progress))
            self.speed.setText(strings.speed_text(progress))
        else:
            # Moves without a number, because there is none to show.
            self.bar.setRange(0, 0)
            self.amount.setText("")
            self.speed.setText("")
        if status.waits_for_tor:
            self.amount.setText(strings.WAITS_FOR_TOR)
        self.amount.setVisible(bool(self.amount.text()))

    def _show_buttons(self, status: UpdateStatus, is_open: bool) -> None:
        state, can_install = status.state, self._service.can_install
        primary, later, hint = "", strings.CLOSE, ""
        match state:
            case UpdateState.DOWNLOADING:
                later = strings.CANCEL_DOWNLOAD
                is_tor = status.transport is Transport.TOR
                hint = strings.UPDATE_VIA_TOR if is_tor else strings.UPDATE_VIA_DIRECT
            case UpdateState.READY:
                primary, later, hint = (
                    strings.RESTART_AND_UPDATE,
                    strings.REMIND_LATER,
                    strings.INSTALL_HINT,
                )
                if count := self._unfinished():
                    hint = f"{hint}\n\n{strings.interrupted_by_update(count)}"
            case UpdateState.PREPARING | UpdateState.WAITING:
                hint = strings.PREPARING_HINT
            case UpdateState.FAILED:
                primary = strings.TRY_AGAIN
                hint = strings.UNTRUSTED_UPDATE if status.is_untrusted else ""
            case _ if is_open:
                primary, later = strings.UPDATE_NOW, strings.REMIND_LATER
        if not can_install:
            hint = strings.INSTALL_FROM_SOURCE
        self.primary_button.setText(primary)
        self.primary_button.setVisible(bool(primary))
        self.primary_button.setEnabled(can_install)
        self.later_button.setText(later)
        self.later_button.setVisible(state not in _RUNNING)
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint))

    # --- Actions ----------------------------------------------------------------------------------

    def _continue(self) -> None:
        if self._state is UpdateState.READY:
            self._service.install()
        else:
            self._service.download()

    def _put_off(self) -> None:
        if self._state is UpdateState.DOWNLOADING:
            self._service.cancel()
            return
        if self._state in (UpdateState.AVAILABLE, UpdateState.READY):
            self._service.postpone()
        self.close()

    def _skip(self) -> None:
        self._service.skip()
        self.close()

    def _show_history(self) -> None:
        ReleaseHistoryDialog(self, self._service.status.history, self._release).open()


class ReleaseHistoryDialog(QDialog):
    """Every signed version with its notes. It needs no connection and opens no browser."""

    chosen = Signal(object)

    def __init__(
        self,
        parent: QWidget | None,
        releases: tuple[SignedRelease, ...],
        selected: SignedRelease | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(strings.RELEASE_HISTORY)
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(700, 500)
        self.setMinimumSize(520, 340)
        self._releases = releases
        self.versions = QListWidget(objectName="profiles")
        self.versions.setAccessibleName(strings.RELEASE_HISTORY)
        self.versions.setItemDelegate(TwoLineDelegate(self.versions))
        self.versions.setMouseTracking(True)
        self.versions.setFixedWidth(200)
        self.notes = ReleaseNotes()
        for release in releases:
            item = QListWidgetItem(release.version)
            channel, day = strings.CHANNELS[release.channel], iso_day(release.published_at)
            item.setData(DETAIL_ROLE, f"{channel} · {day}" if day else channel)
            self.versions.addItem(item)
        columns = QHBoxLayout()
        columns.setSpacing(12)
        columns.addWidget(self.versions)
        columns.addWidget(self.notes, 1)
        close = push_button(strings.CLOSE)
        close.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(close)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(6)
        layout.addWidget(label(strings.RELEASE_HISTORY, "title"))
        layout.addWidget(
            label(strings.HISTORY_HINT if releases else strings.NO_HISTORY, "small", wrap=True)
        )
        layout.addSpacing(8)
        layout.addLayout(columns, 1)
        layout.addSpacing(8)
        layout.addLayout(bottom)
        self.versions.setVisible(bool(releases))
        self.notes.setVisible(bool(releases))
        if not releases:
            layout.addStretch(1)
        self.versions.itemSelectionChanged.connect(self._show_selected)
        if releases:
            self.versions.setCurrentRow(releases.index(selected) if selected in releases else 0)

    def _show_selected(self) -> None:
        for index in self.versions.selectedIndexes():
            self.notes.show_notes(self._releases[index.row()].notes)
