"""What the interface says and allows about Tor. No process and no connection is started."""

import pytest
from PySide6.QtCore import Qt

from hermit.core.errors import BlockedError
from hermit.core.events import NetworkStatusChanged
from hermit.models.network import (
    HostStatus,
    LanStatus,
    NetworkPhase,
    NetworkStatus,
    TcpState,
    TcpStatus,
)
from hermit.models.network_profile import ConnectionType, NetworkMode, Transport
from hermit.models.tor import OnionState, OnionStatus, TorState, TorStatus
from hermit.ui import strings
from hermit.ui.components.status_view import status_color
from hermit.ui.connection_panel import ConnectionPanel, connection_facts, privacy_note
from hermit.ui.dialogs import ConfirmDialog
from hermit.ui.network_page import NetworkPage
from hermit.ui.settings_dialog import NETWORK
from hermit.ui.theme import COLORS

CONNECTED = TorStatus(TorState.CONNECTED, 100, "Done")
PROBLEM = "Tor makes no progress."


def tor_status(tor: TorStatus = CONNECTED, **values) -> NetworkStatus:
    values = {"address_ready": True} | values
    return NetworkStatus(NetworkPhase.RUNNING, transport=Transport.TOR, tor=tor, **values)


def dialog(window, kind):
    found = [d for d in window.findChildren(kind) if d.isVisible()]
    assert len(found) == 1, found
    return found[0]


@pytest.fixture
def page(window) -> NetworkPage:
    window.open_settings()
    window.settings_dialog.show_page(NETWORK)
    return window.settings_dialog.network


def saved(app) -> Transport:
    return app.profiles.get(app.network_profile.id).transport


# --- Choosing the transport -----------------------------------------------------------------------


def test_direct_is_the_default_and_tor_explains_itself(page, app):
    assert page.transport.value is Transport.DIRECT and not page.protection.isVisible()
    page.lan_checkbox.setChecked(True)
    page.transport.choices.select(Transport.TOR)
    assert page.protection.isVisible()
    assert page.protection.state.text() == strings.AFTER_RESTART  # Not active yet.
    assert not page.lan_checkbox.isEnabled() and not page.lan_checkbox.isChecked()
    assert page.lan_hint.text() == strings.LAN_NOT_WITH_TOR
    assert "do not see your IP address" in page.nodes_note.text()
    assert page.host_input.isEnabled()
    page.transport.choices.select(Transport.DIRECT)  # Everything is as before.
    assert page.lan_checkbox.isChecked() and page.lan_checkbox.isEnabled()
    assert not page.tcp_checkbox.isChecked() and page.tcp_checkbox.isEnabled()
    assert saved(app) is Transport.DIRECT


def test_tor_is_saved_and_leaving_it_needs_a_confirmation(page, app, window):
    page.lan_checkbox.setChecked(True)
    page.apply_button.click()
    page.transport.choices.select(Transport.TOR)
    page.apply_button.click()
    assert page.network_note.property("role") == "error"
    assert saved(app) is Transport.DIRECT  # Without a node nothing is saved.
    page.host_input.setText("node.example.org")
    page.port_input.setText("4242")
    page.apply_button.click()
    assert saved(app) is Transport.TOR and page.restart_notice.isVisible()
    assert app.settings.current.lan_enabled  # The choice for direct connections is kept.

    page.transport.choices.select(Transport.DIRECT)
    page.apply_button.click()
    question = dialog(window, ConfirmDialog)
    assert saved(app) is Transport.TOR
    question.cancel_button.click()
    assert saved(app) is Transport.TOR
    page.apply_button.click()
    dialog(window, ConfirmDialog).confirm_button.click()
    assert saved(app) is Transport.DIRECT


def test_onion_address_is_refused_without_tor(page, app):
    page.tcp_checkbox.setChecked(True)
    page.host_input.setText("2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion")
    page.port_input.setText("4242")
    page.apply_button.click()
    assert "Tor" in page.network_note.text() and not app.settings.current.tcp_enabled
    page.test_button.click()
    assert "Tor" in page.test_note.text()


def test_connection_test_uses_the_chosen_transport(page, app, monkeypatch, qtbot):
    used = []

    def refuse(host, port, transport, is_cancelled):
        used.append((host, port, transport))
        raise BlockedError("Blocked by the kill switch.")

    monkeypatch.setattr(app, "open_test_connection", refuse)
    page.transport.choices.select(Transport.TOR)
    page.host_input.setText("node.example.org")
    page.port_input.setText("4242")
    page.test_button.click()
    qtbot.waitUntil(lambda: page.test_note.text() == "Blocked by the kill switch.")
    assert used == [("node.example.org", 4242, Transport.TOR)]


@pytest.mark.parametrize(
    ("connection", "values", "fixed"),
    [
        (ConnectionType.LAN, {}, Transport.TOR),
        (ConnectionType.TCP_HOST, {"host": "127.0.0.1", "port": 4242}, Transport.TOR),
        (ConnectionType.ONION_HOST, {}, Transport.DIRECT),
    ],
)
def test_impossible_transports_are_disabled_with_a_reason(app, show, connection, values, fixed):
    profile = app.profiles.create_private(
        name="N",
        network_id="some-network",
        password="correct-horse-battery-staple",
        connection=connection,
        user_name="Me",
        **values,
    )
    app.profiles.select(profile.id)
    app.network_profile = app.profiles.selected
    window = show(app)
    window.open_settings()
    window.settings_dialog.show_page(NETWORK)
    choice = window.settings_dialog.network.transport
    assert not choice.choices.buttons[fixed].isEnabled() and choice.value is not fixed
    assert choice.reason.isVisible() and choice.reason.text()


# --- Status ---------------------------------------------------------------------------------------


def test_progress_of_tor_is_shown_until_it_is_connected(page, app, qtbot):
    connecting = TorStatus(TorState.CONNECTING, 45, "Loading relay descriptors")
    app.events.publish(NetworkStatusChanged(tor_status(connecting)))
    qtbot.waitUntil(page.tor_progress.isVisible)
    assert page.tor_progress.value() == 45
    assert page.status_view.headline.text() == "Connecting to Tor"
    assert "45%" in page.status_view.detail.text()
    assert status_color(tor_status(connecting)) != COLORS.connected
    app.events.publish(NetworkStatusChanged(tor_status()))
    qtbot.waitUntil(lambda: not page.tor_progress.isVisible())
    # Tor works, but there is no other node of Reticulum yet.
    assert status_color(tor_status()) != COLORS.connected


def test_blocked_connection_is_explained_above_the_conversation(app, show, qtbot, monkeypatch):
    retried = []
    monkeypatch.setattr(app, "retry_connection", lambda: retried.append(True))
    window = show(app)
    notice = window.workspace.connection_notice
    assert not notice.isVisible()
    blocked = TorStatus(TorState.BLOCKED, 10, "", PROBLEM)
    app.events.publish(NetworkStatusChanged(tor_status(blocked)))
    qtbot.waitUntil(notice.isVisible)
    assert "Your messages remain queued" in notice.text.text()
    assert notice.details.text() == PROBLEM
    assert window.workspace.sidebar.status.headline.text() == "Connection blocked"
    notice.retry_button.click()
    assert retried == [True]
    notice.settings_button.click()
    assert window.settings_dialog.pages.currentIndex() == NETWORK
    app.events.publish(NetworkStatusChanged(tor_status()))
    qtbot.waitUntil(lambda: not notice.isVisible())


def test_connection_panel_opens_from_the_indicator(window, app, qtbot):
    status = NetworkStatus(
        NetworkPhase.RUNNING, tcp=TcpStatus(TcpState.CONNECTED, "example.org:1"), address_ready=True
    )
    window.workspace.set_status(status)
    qtbot.mouseClick(window.workspace.sidebar.status, Qt.MouseButton.LeftButton)
    panel = window.findChild(ConnectionPanel)
    assert panel.isVisible() and window.screen().availableGeometry().contains(panel.geometry())
    assert panel.facts[strings.FACT_ENDPOINT] == "example.org:1"
    assert strings.FACT_KILL_SWITCH not in panel.facts
    assert "IP address" in panel.note.text()
    window.workspace.set_status(tor_status(TorStatus(TorState.BLOCKED, 0, "", PROBLEM)))
    assert panel.facts[strings.FACT_KILL_SWITCH] == "Active" and panel.retry_button.isVisible()
    qtbot.keyClick(panel, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: window.workspace.panel is None)
    window.workspace.show_connection()
    window.workspace.panel.settings_button.click()
    assert window.settings_dialog.isVisible() and window.workspace.panel is None


def test_facts_do_not_claim_more_than_the_session_shows(app):
    facts = dict(connection_facts(app, tor_status()))
    assert facts[strings.FACT_TOR] == "Connected"
    assert facts[strings.FACT_RETICULUM] == "Not connected"
    assert facts[strings.FACT_DISCOVERY] == strings.BLOCKED
    local = NetworkStatus(NetworkPhase.RUNNING, lan=LanStatus(True, True, 0), address_ready=True)
    assert dict(connection_facts(app, local))[strings.FACT_RETICULUM] == "Ready, nobody connected"
    texts = [
        privacy_note(status, None)
        for status in (local, tor_status(), NetworkStatus(NetworkPhase.RUNNING))
    ]
    for text in texts:
        for claim in ("anonymous", "untraceable", "100%", "military", "secure"):
            assert claim not in text.lower()


def test_published_is_not_called_reachable():
    published = OnionStatus(OnionState.PUBLISHED, "x.onion")
    assert "not checked" in strings.onion_text(published)
    status = tor_status(
        mode=NetworkMode.PRIVATE, onion=published, host=HostStatus(True, True, "127.0.0.1:1")
    )
    assert strings.network_detail(status) == "Service published, nobody connected yet"
    assert status_color(status) != COLORS.connected  # Nobody else was seen yet.
