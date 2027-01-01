"""The new version in the main window, its dialog, and the updates page of the settings."""

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QLabel, QTextEdit

from fakes import OfflineApplication
from hermit.config.paths import AppPaths
from hermit.models.network_profile import ConnectionType, Transport
from hermit.models.update import (
    Channel,
    CheckInterval,
    Obstacle,
    Progress,
    SignedRelease,
    UpdateCheck,
    UpdateState,
    UpdateStatus,
)
from hermit.ui import strings
from hermit.ui.components.release_notes import ReleaseNotes
from hermit.ui.dialogs import ConfirmDialog
from hermit.ui.settings_dialog import UPDATES
from hermit.ui.update_dialog import ReleaseHistoryDialog
from hermit.updates.first_start import FirstStart
from hermit.updates.installation import Installation, Journal
from update_tools import Developer, GitHub, connect, package_of

NEW, OLDER = "99.0.0-alpha.2", "99.0.0-alpha.1"


def release(version=NEW, notes="- Something new"):
    name = f"Hermit-v{version}-Windows-x64.zip"
    return SignedRelease(
        version, Channel.ALPHA, name, 68_400_000, "0" * 64, 150_000_000, "1.0.0",
        "2026-12-28T12:00:00Z", notes,
    )  # fmt: skip


class Service:
    """Shows what the interface asks for. The real service has its own tests."""

    def __init__(self, app):
        self.app, self.calls = app, []
        self.status, self.can_install = UpdateStatus(), True

    def set(self, state=UpdateState.IDLE, **values):
        from hermit.core.events import UpdateStatusChanged

        self.status = UpdateStatus(state, **values)
        self.app.events.publish(UpdateStatusChanged(self.status))

    def stop(self): ...

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda: self.calls.append(name)


@pytest.fixture
def service(app):
    app.start()
    app.updates.stop()
    app.updates = Service(app)
    return app.updates


@pytest.fixture
def window(service, app, show):
    return show(app)


@pytest.fixture
def indicator(window):
    return window.workspace.sidebar.update_indicator


@pytest.fixture
def dialog(service, window, qtbot):
    service.set(UpdateState.AVAILABLE, release=release())
    window.show_update()
    qtbot.waitUntil(window.update_dialog.isVisible)
    return window.update_dialog


# --- Main window ----------------------------------------------------------------------------------


def test_new_version_is_shown_until_it_is_installed(service, window, indicator, app, qtbot):
    assert not indicator.isVisible()
    service.set(UpdateState.AVAILABLE, release=release())
    qtbot.waitUntil(indicator.isVisible)
    assert indicator.accessibleName() == f"Update available. Version {NEW}"
    assert not indicator.property("quiet")
    # Above the connection, inside of the sidebar.
    status = window.workspace.sidebar.status
    assert indicator.geometry().bottom() < status.geometry().top()

    service.set(UpdateState.AVAILABLE, release=release(), is_postponed=True)
    qtbot.waitUntil(lambda: indicator.property("quiet"))
    assert indicator.isVisible()
    service.set(UpdateState.DOWNLOADING, release=release(), progress=Progress(67, 100))
    qtbot.waitUntil(lambda: indicator.detail.text() == "67 %")
    service.set(UpdateState.IDLE)
    qtbot.waitUntil(lambda: not indicator.isVisible())


def test_notifications_can_be_switched_off(service, window, indicator, app, qtbot):
    app.update_preferences(update_notify=False)
    service.set(UpdateState.AVAILABLE, release=release())
    qtbot.wait(50)
    assert not indicator.isVisible()
    service.set(UpdateState.READY, release=release())  # The user has started this.
    qtbot.waitUntil(indicator.isVisible)


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Space, None])
def test_indicator_opens_the_details(service, window, indicator, qtbot, key):
    service.set(UpdateState.AVAILABLE, release=release())
    qtbot.waitUntil(indicator.isVisible)
    if key is None:
        qtbot.mouseClick(indicator, Qt.MouseButton.LeftButton)
    else:
        qtbot.keyClick(indicator, key)
    assert window.update_dialog.version.text() == NEW
    window.update_dialog.close()
    assert window.update_dialog is None
    assert indicator.isVisible()  # Closing the dialog decides nothing.
    assert service.calls == []


def test_user_knows_about_github_before_the_first_check(service, window, app, qtbot):
    notice = window.workspace.sidebar.update_notice
    assert notice.isVisible() and "IP address" in notice.text.text()
    notice.accept_button.click()
    assert not notice.isVisible()
    assert app.preferences.update_notice_seen
    assert service.calls == ["settings_changed"]


@pytest.mark.parametrize(
    "status",
    [UpdateStatus(obstacle=obstacle) for obstacle in Obstacle],
)
def test_notice_only_appears_where_hermit_would_contact_github(service, app, show, status):
    service.status = status
    assert not show(app).workspace.sidebar.update_notice.isVisible()


def test_notice_leads_to_the_settings(service, window, app):
    window.workspace.sidebar.update_notice.settings_button.click()
    assert window.settings_dialog.pages.currentIndex() == UPDATES
    window.settings_dialog.updates.checks.setChecked(False)
    assert app.preferences.update_notice_seen and not app.preferences.update_checks
    window.settings_dialog.close()
    assert not window.workspace.sidebar.update_notice.isVisible()


# --- Dialog ---------------------------------------------------------------------------------------


def test_details_are_the_real_ones(dialog):
    values = (dialog.version.text(), dialog.package_size.text(), dialog.channel.text())
    assert values == (NEW, "68.4 MB", "Alpha")
    # A name would hide the value from a screen reader.
    assert not any(value.accessibleName() for value in (dialog.version, dialog.package_size))
    assert "Something new" in dialog.notes.toPlainText()
    assert not dialog.progress_section.isVisible() and not dialog.checks_section.isVisible()


def test_way_to_the_installation(dialog, service, qtbot):
    dialog.primary_button.click()
    assert service.calls == ["download"]
    progress = Progress(45_800_000, 68_400_000, 4_200_000.0)
    service.set(UpdateState.DOWNLOADING, release=release(), progress=progress)
    qtbot.waitUntil(dialog.progress_section.isVisible)
    assert dialog.bar.value() == 669 and dialog.bar.maximum() == 1000
    assert dialog.amount.text() == "45.8 MB of 68.4 MB"
    assert dialog.speed.text() == "4.2 MB/s · 6 seconds left"
    assert not dialog.primary_button.isVisible()

    service.set(UpdateState.VERIFYING, release=release())
    qtbot.waitUntil(lambda: dialog.heading.text() == strings.UPDATE_VERIFYING)
    assert dialog.bar.maximum() == 0  # Only that something happens, without a number.
    assert not dialog.checks_section.isVisible()

    checks = tuple(UpdateCheck)
    service.set(UpdateState.READY, release=release(), checks=checks)
    qtbot.waitUntil(dialog.checks_section.isVisible)
    assert all(line.isVisible() for line in dialog.checks.values())
    assert dialog.primary_button.text() == strings.RESTART_AND_UPDATE
    assert service.calls == ["download"]  # Nothing is installed without the user.
    dialog.primary_button.click()
    assert service.calls == ["download", "install"]


def test_only_real_results_are_shown(dialog, service, qtbot):
    service.set(UpdateState.READY, release=release(), checks=(UpdateCheck.DOWNLOADED,))
    qtbot.waitUntil(dialog.checks_section.isVisible)
    visible = [check for check, line in dialog.checks.items() if line.isVisible()]
    assert visible == [UpdateCheck.DOWNLOADED]
    assert strings.speed_text(Progress(5, 10)) == ""


def test_messages_that_the_restart_interrupts_are_mentioned(service, window, app, qtbot):
    count = 0
    app.messaging.unfinished_count = lambda: count
    for count, text in ((0, None), (1, "One message has"), (3, "3 messages have")):  # noqa: B007
        service.set(UpdateState.READY, release=release())
        qtbot.waitUntil(lambda: window.workspace.sidebar.update_indicator.isVisible())
        window.show_update()
        hint = window.update_dialog.hint.text()
        assert text in hint if text else "delivered" not in hint
        window.update_dialog.close()


def test_download_can_be_cancelled(dialog, service, qtbot):
    service.set(UpdateState.DOWNLOADING, release=release())
    qtbot.waitUntil(lambda: dialog.later_button.text() == strings.CANCEL_DOWNLOAD)
    dialog.later_button.click()
    assert service.calls == ["cancel"] and dialog.isVisible()


def test_waiting_for_tor_is_explained(dialog, service, window, qtbot):
    service.set(
        UpdateState.DOWNLOADING, release=release(), transport=Transport.TOR, waits_for_tor=True
    )
    qtbot.waitUntil(lambda: dialog.amount.text() == strings.WAITS_FOR_TOR)
    assert dialog.hint.text() == strings.UPDATE_VIA_TOR


@pytest.mark.parametrize(
    ("button", "call"), [("later_button", "postpone"), ("skip_button", "skip")]
)
def test_not_now(dialog, service, window, button, call):
    getattr(dialog, button).click()
    assert service.calls == [call]
    assert window.update_dialog is None


def test_problem_can_be_repeated(dialog, service, qtbot):
    service.set(UpdateState.FAILED, release=release(), error="<b>No connection.</b>")
    qtbot.waitUntil(dialog.error.isVisible)
    assert dialog.error.text() == "<b>No connection.</b>"
    assert dialog.error.textFormat() is Qt.TextFormat.PlainText
    dialog.primary_button.click()
    assert service.calls == ["download"]
    service.set(UpdateState.FAILED, release=release(), error="Other", is_untrusted=True)
    qtbot.waitUntil(lambda: dialog.hint.text() == strings.UNTRUSTED_UPDATE)


def test_source_code_cannot_be_updated(service, window, qtbot):
    service.can_install = False
    service.set(UpdateState.AVAILABLE, release=release())
    window.show_update()
    assert not window.update_dialog.primary_button.isEnabled()
    assert window.update_dialog.hint.text() == strings.INSTALL_FROM_SOURCE


def test_hermit_closes_when_everything_is_prepared(service, window, qtbot):
    window.open_settings()
    service.set(UpdateState.READY, release=release())
    window.show_update()
    restarts = []
    window.restart_requested.connect(lambda: restarts.append(True))
    service.set(UpdateState.PREPARING, release=release())
    qtbot.waitUntil(lambda: not window.update_dialog.later_button.isVisible())
    assert window.isVisible()
    service.set(UpdateState.WAITING, release=release())
    qtbot.waitUntil(lambda: not window.isVisible())
    assert restarts == []  # The helper starts the new version, and not this process.


# --- Release notes --------------------------------------------------------------------------------

DANGEROUS = """# Title #
Text with **bold** and `code`, and [a link](https://example.org/x "title").
<script>alert(1)</script><img src="https://example.org/pixel.png">
<a href="file:///C:/Windows">click</a> &lt;b&gt;
![picture](https://example.org/tracker.png)

* one
  - two
1. three
***
```
powershell -Command "evil"
# no heading
```
"""


def test_notes_are_only_text(qtbot):
    view = ReleaseNotes()
    qtbot.addWidget(view)
    view.show_notes(DANGEROUS)
    lines = view.toPlainText().splitlines()
    assert lines[0] == "Title"
    assert "Text with bold and code, and a link (https://example.org/x)." in lines[1]
    assert '<script>alert(1)</script><img src="https://example.org/pixel.png">' in lines[1]
    assert '<a href="file:///C:/Windows">click</a> &lt;b&gt; picture' in lines[1]
    assert [line.strip("•\t") for line in lines[2:5]] == ["one", "two", "three"]
    assert lines[5:] == ['powershell -Command "evil"', "# no heading"]
    block = view.document().begin()
    while block.isValid():
        for fragment in block:
            form = fragment.fragment().charFormat()
            assert not form.isAnchor() and not form.isImageFormat()
        block = block.next()
    assert isinstance(view, QTextEdit) and view.isReadOnly()
    assert view.loadResource(2, QUrl("https://example.org/pixel.png")) is None
    view.show_notes("")
    assert view.toPlainText() == strings.NO_NOTES
    view.show_notes("line\n\n" * 100_000)
    assert view.document().blockCount() < 1600


def texts(widget):
    return [label.text() for label in widget.findChildren(QLabel)]


def test_history(service, window, qtbot):
    window.open_update_settings()
    page = window.settings_dialog.updates
    page.history_button.click()
    unknown = page.findChild(ReleaseHistoryDialog)
    assert not unknown.versions.isVisible() and strings.NO_HISTORY in texts(unknown)
    unknown.close()
    service.set(last_success=1.0, history=())
    page.history_button.click()
    empty = page.findChildren(ReleaseHistoryDialog)[-1]
    assert not empty.versions.isVisible() and strings.EMPTY_HISTORY in texts(empty)
    empty.close()
    history = (release(notes="new notes"), release(OLDER, "old notes"))
    service.set(UpdateState.AVAILABLE, release=history[0], history=history)
    page.history_button.click()
    dialog = page.findChildren(ReleaseHistoryDialog)[-1]
    assert dialog.versions.count() == 2 and "new notes" in dialog.notes.toPlainText()
    dialog.versions.setCurrentRow(1)
    assert "old notes" in dialog.notes.toPlainText()
    dialog.close()


# --- Settings -------------------------------------------------------------------------------------


@pytest.fixture
def page(window):
    window.open_update_settings()
    return window.settings_dialog.updates


def test_preferences_are_saved_at_once(page, service, app):
    assert (page.checks.isChecked(), page.download.isChecked(), page.notify.isChecked()) == (
        True, False, True,
    )  # fmt: skip
    assert page.channel.currentData() == Channel.ALPHA
    assert page.interval.currentText() == "Every 12 hours"
    page.download.setChecked(True)
    page.notify.setChecked(False)
    page.channel.setCurrentIndex(page.channel.findData(Channel.STABLE))
    page.channel.activated.emit(0)
    page.interval.setCurrentIndex(page.interval.findData(CheckInterval.WEEK))
    page.interval.activated.emit(0)
    saved = app.preferences
    assert (saved.update_download, saved.update_notify) == (True, False)
    assert saved.update_channel is Channel.STABLE
    assert saved.update_interval is CheckInterval.WEEK
    assert strings.CHANNEL_HINTS[Channel.STABLE] in page.channel_hint.text()
    assert service.calls == ["settings_changed"] * 4
    page.checks.setChecked(False)
    assert not page.interval.isEnabled()


def test_states_of_the_search(page, service, qtbot):
    def shows(text):
        qtbot.waitUntil(lambda: text in page.state.text())

    shows("not looked for updates yet")
    page.check_button.click()
    assert service.calls == ["check_now"]
    service.set(UpdateState.CHECKING)
    shows("Looking for updates")
    assert not page.check_button.isEnabled()
    service.set(UpdateState.CHECKING, waits_for_tor=True)
    shows("Waiting for Tor")
    service.set(UpdateState.IDLE, last_success=1_800_000_000.0)
    shows("the newest one in the channel “Alpha”")
    assert page.last_check.text() != strings.NEVER
    # A failed search is something else than no new version.
    service.set(UpdateState.FAILED, check_error="No connection.", last_success=1.0)
    shows("could not look for updates. No connection.")
    assert page.state.property("role") == "error"
    service.set(UpdateState.AVAILABLE, release=release())
    shows(f"Update available: Version {NEW}")
    assert page.show_button.isVisible()
    page.show_button.click()
    assert page.window().parent().update_dialog.isVisible()


@pytest.mark.parametrize("obstacle", list(Obstacle))
def test_reasons_for_no_updates(page, service, qtbot, obstacle):
    service.set(obstacle=obstacle)
    qtbot.waitUntil(lambda: page.state.text() == strings.OBSTACLES[obstacle])
    assert not page.check_button.isEnabled() and not page.show_button.isVisible()


@pytest.mark.parametrize("transport", list(Transport))
def test_what_github_learns(page, service, qtbot, transport):
    service.set(transport=transport)
    qtbot.waitUntil(lambda: page.transport.text() == strings.TRANSPORTS[transport])
    assert page.privacy.text() == strings.UPDATE_PRIVACY[transport]


def test_permission_of_a_private_network(app, show, page):
    assert not page.consent.isVisibleTo(page)  # Only a private network needs it.
    profile = app.profiles.create_private(
        name="N", network_id="some-network", password="correct-horse-battery-staple",
        connection=ConnectionType.LAN, user_name="Me",
    )  # fmt: skip
    app.profiles.select(profile.id)
    app.network_profile = app.profiles.selected
    other = show(app)
    other.open_update_settings()
    consent = other.settings_dialog.updates.consent
    assert consent.isVisibleTo(other.settings_dialog.updates) and not consent.isChecked()
    consent.setChecked(True)
    assert app.settings.current.updates_allowed


# --- After an update ------------------------------------------------------------------------------


@pytest.fixture
def installation(tmp_path):
    directory = tmp_path / "Hermit"
    directory.mkdir()
    return Installation(directory)


def window_after(app, first_start, qtbot):
    from hermit.ui.appearance import Appearance
    from hermit.ui.main_window import MainWindow

    app.update_settings(announce_notice=False)
    window = MainWindow(app, Appearance(), first_start)
    qtbot.addWidget(window)
    window.show()
    window.show_pending_notices()
    return window


def test_installed_update_is_confirmed(app, installation, qtbot):
    window = window_after(app, FirstStart(installation, "token"), qtbot)
    assert "updated to version" in window.workspace.sidebar.notice.text()


def test_undone_update_is_explained_once(app, installation, qtbot, tmp_path):
    journal = Journal(UpdateState.FAILED, OLDER, NEW, 1.0, error="Reason.", was_started=True)
    installation.write(journal)
    app.set_aside.append(tmp_path / "hermit.db.newer-1.bak")
    window = window_after(app, FirstStart.begin(installation), qtbot)
    dialog = window.findChild(ConfirmDialog)
    assert NEW in dialog.heading.text()
    assert not dialog.cancel_button.isVisible()
    texts = " ".join(label.text() for label in dialog.findChildren(type(dialog.heading)))
    assert "Reason." in texts and "hermit.db.newer-1.bak" in texts
    dialog.confirm_button.click()
    assert installation.journal.is_acknowledged
    assert FirstStart.begin(installation).problem is None


# --- With the real service ------------------------------------------------------------------------


def test_from_the_search_to_the_download(tmp_path, qtbot, show, monkeypatch):
    github, developer = GitHub(tmp_path / "server"), Developer(tmp_path / "developer")
    developer.publish(NEW, package_of(NEW) + b"\0" * 500_000, notes="# News")
    github.upload(developer, NEW)
    monkeypatch.setattr(
        "hermit.network.connector.socket.create_connection",
        lambda address, timeout: connect(*address, None),
    )
    source = github.source(developer.trusted_root)
    app = OfflineApplication(AppPaths.resolve(tmp_path / "other"), source)
    installed = Installation(tmp_path / "Hermit")
    monkeypatch.setattr("hermit.application.Installation.current", lambda: installed)
    app.open()
    try:
        app.create_profile("Me")
        window = show(app)
        window.open_update_settings()
        window.settings_dialog.updates.check_button.click()
        qtbot.waitUntil(window.settings_dialog.updates.show_button.isVisible, timeout=15_000)
        window.settings_dialog.updates.show_button.click()
        dialog = window.update_dialog
        assert dialog.notes.toPlainText() == "News"
        dialog.primary_button.click()
        qtbot.waitUntil(dialog.checks_section.isVisible, timeout=15_000)
        assert dialog.primary_button.text() == strings.RESTART_AND_UPDATE
        window.close()
    finally:
        app.close()
        github.close()
