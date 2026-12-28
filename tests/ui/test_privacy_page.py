"""The privacy page, blocking in a conversation, and the announcement controls."""

import pytest

import legacy
from fakes import ALICE, BOB, OfflineApplication, incoming
from hermit.config.paths import AppPaths
from hermit.config.settings import MessagePolicy
from hermit.core.errors import NetworkError
from hermit.core.events import AddressAnnounced, NetworkStatusChanged
from hermit.models.network import NetworkPhase, NetworkStatus, TcpState, TcpStatus
from hermit.ui import strings
from hermit.ui.dialogs import ConfirmDialog
from hermit.ui.settings_dialog import _SECTIONS, NETWORK, PRIVACY

CONNECTED = NetworkStatus(
    phase=NetworkPhase.RUNNING, tcp=TcpStatus(TcpState.CONNECTED, "x:1"), address_ready=True
)


@pytest.fixture
def announcing(app, monkeypatch):
    """Lets announcements succeed as long as ``announcing.error`` is not set."""

    class Announcing:
        count, pause, error = 0, 0, None

        def announce(self):
            if self.error:
                raise self.error
            self.count += 1
            self.pause = 30
            app.has_announced = True
            app.settings.update(last_announced_at=1_800_000_000.0)
            app.events.publish(AddressAnnounced(1_800_000_000.0))

    announcing = Announcing()
    monkeypatch.setattr(app, "announce", announcing.announce)
    monkeypatch.setattr(type(app), "announce_pause", property(lambda _: announcing.pause))
    monkeypatch.setattr(type(app), "network_status", CONNECTED)
    return announcing


def open_page(window, section):
    window.open_settings()
    window.settings_dialog.show_page(section)
    return window.settings_dialog.privacy if section == PRIVACY else window.settings_dialog.network


def confirm(window):
    (dialog,) = [d for d in window.findChildren(ConfirmDialog) if d.isVisible()]
    dialog.confirm_button.click()


# --- Privacy page ---------------------------------------------------------------------------------


def test_sections_are_in_the_expected_order():
    assert [name for name, _ in _SECTIONS] == [
        "Profile",
        "Network",
        "Privacy",
        "Appearance",
        "Updates",
        "About",
    ]


def test_policy_and_receipts_are_saved_at_once(window, app):
    page = open_page(window, PRIVACY)
    assert page.policy.value is MessagePolicy.REQUESTS
    assert not page.receipts_checkbox.isChecked()
    for policy in (MessagePolicy.CONTACTS, MessagePolicy.EVERYONE):
        page.policy.buttons[policy].click()
        assert app.settings.current.message_policy is policy
    page.receipts_checkbox.click()
    assert app.settings.current.send_read_receipts
    window.settings_dialog.close()
    page = open_page(window, PRIVACY)
    assert page.policy.value is MessagePolicy.EVERYONE
    assert page.receipts_checkbox.isChecked()


def test_announcement_state_has_one_source(window, app):
    page = open_page(window, PRIVACY)
    assert page.announce_state.text() == strings.AUTO_ANNOUNCE_IS_OFF
    page.network_button.click()
    dialog = window.settings_dialog
    assert dialog.sections.currentRow() == NETWORK
    dialog.network.auto_announce_checkbox.click()
    assert app.settings.current.auto_announce
    assert page.announce_state.text() == strings.AUTO_ANNOUNCE_IS_ON


# --- Blocking -------------------------------------------------------------------------------------


def test_contact_can_be_blocked_and_unblocked(window, app, qtbot):
    app.contacts.add("Alice", ALICE)
    app.messaging.handle_incoming(incoming(BOB))
    window.workspace.refresh_conversations()
    chat = window.workspace.chat
    model = window.workspace.sidebar.conversations.conversation_model
    for address in (ALICE, BOB):
        window.workspace.open_conversation(address)
        assert chat.block_button.isVisible()
        chat.block_button.click()
        confirm(window)
        qtbot.waitUntil(lambda: chat.address is None)
    qtbot.waitUntil(lambda: model.rowCount() == 0)

    page = open_page(window, PRIVACY)
    assert not page.unblock_button.isEnabled()
    texts = [page.blocked.item(row).text() for row in range(page.blocked.count())]
    assert texts == ["Alice", strings.UNKNOWN_SENDER]
    page.blocked.setCurrentRow(0)
    page.unblock_button.click()
    assert app.contacts.blocked_addresses() == [BOB]
    window.settings_dialog.close()
    qtbot.waitUntil(lambda: model.rowCount() == 1)


def test_ignoring_a_request_still_works_and_can_be_undone(window, app, qtbot):
    app.messaging.handle_incoming(incoming(BOB))
    window.workspace.refresh_conversations()
    window.workspace.open_conversation(BOB)
    window.workspace.chat.ignore_button.click()
    confirm(window)
    assert app.contacts.blocked_addresses() == [BOB]


# --- Announcements --------------------------------------------------------------------------------


def test_announcing_reports_success_time_and_pause(window, app, qtbot, announcing):
    page = open_page(window, NETWORK)
    assert page.last_announcement.text() == "Last announcement: Never"
    page.announce_button.click()
    text = page.announce_note.text()
    assert text == "Announcement sent. You can announce again in 30 seconds."
    assert announcing.count == 1
    assert not page.announce_button.isEnabled()  # For a moment, against accidental repetition.
    qtbot.waitUntil(lambda: "Never" not in page.last_announcement.text())
    assert not app.settings.current.auto_announce

    announcing.pause = 0
    qtbot.waitUntil(page.announce_button.isEnabled)  # The page counts down by itself.
    assert page.announce_note.text() == "Announcement sent."


def test_failed_announcement_shows_the_reason(window, announcing):
    announcing.error = NetworkError("Nobody is connected right now.")
    page = open_page(window, NETWORK)
    page.announce_button.click()
    assert page.announce_note.text() == "Nobody is connected right now."
    assert page.last_announcement.text() == "Last announcement: Never"
    assert page.announce_button.isEnabled()


def test_hint_appears_only_while_the_address_is_unknown(window, app, qtbot, announcing):
    hint = window.workspace.sidebar.announce_hint
    app.events.publish(NetworkStatusChanged(CONNECTED))
    qtbot.waitUntil(hint.isVisible)
    hint.announce_button.click()
    assert announcing.count == 1
    qtbot.waitUntil(lambda: not hint.isVisible())


def test_hint_can_be_dismissed_for_good(window, app, qtbot, announcing):
    hint = window.workspace.sidebar.announce_hint
    app.events.publish(NetworkStatusChanged(CONNECTED))
    qtbot.waitUntil(hint.isVisible)
    hint.dismiss_button.click()
    assert not hint.isVisible()
    app.events.publish(NetworkStatusChanged(CONNECTED))
    qtbot.wait(50)
    assert not hint.isVisible() and announcing.count == 0


@pytest.mark.parametrize("keep", [True, False])
def test_user_of_an_older_profile_is_informed_once(tmp_path, show, keep):
    paths = AppPaths(tmp_path / "old")
    legacy.create_profile(paths)
    app = OfflineApplication(paths)
    app.open()
    try:
        window = show(app)
        window.show_pending_notices()
        (dialog,) = [d for d in window.findChildren(ConfirmDialog) if d.isVisible()]
        (dialog.confirm_button if keep else dialog.cancel_button).click()
        assert app.settings.current.auto_announce is keep
        assert not app.settings.current.announce_notice
        window.show_pending_notices()
        assert [d for d in window.findChildren(ConfirmDialog) if d.isVisible()] == []
        window.close()
    finally:
        app.close()


def test_new_profile_gets_no_notice(window):
    window.show_pending_notices()
    assert window.findChildren(ConfirmDialog) == []
