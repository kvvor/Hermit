"""The selection of public nodes on the network page. Every connection attempt is an error."""

import socket

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit, QMainWindow

from hermit.config.public_nodes import PublicNode
from hermit.core.endpoint_check import EndpointResult
from hermit.ui import network_page, strings
from hermit.ui.components.node_selector import NodeSelector
from hermit.ui.settings_dialog import NETWORK

CUSTOM = strings.CUSTOM_ADDRESS


@pytest.fixture(autouse=True)
def no_connections(monkeypatch):
    """Fails the test if anything tries to reach another computer."""

    def refuse(*arguments, **_options):
        raise AssertionError(f"Unexpected connection: {arguments}")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def open_page(app, show):
    windows = []

    def open_page(**settings):
        if settings:
            app.update_settings(**settings)
        for window in windows:
            window.settings_dialog.close()
        if not windows:
            windows.append(show(app))
        windows[0].open_settings()
        windows[0].settings_dialog.show_page(NETWORK)
        return windows[0].settings_dialog.network

    return open_page


@pytest.fixture
def page(open_page):
    page = open_page()
    page.tcp_checkbox.setChecked(True)
    return page


def entries(selector) -> list[str]:
    model = selector.model()
    return [model.index(row, 0).data().split("\n")[0] for row in range(model.rowCount())]


def choose(selector, name) -> None:
    """Select an entry like a user: open the list, move to it, and press Enter."""
    selector.showPopup()
    view = selector.view()
    view.setCurrentIndex(selector.model().index(entries(selector).index(name), 0))
    QTest.keyClick(view, Qt.Key.Key_Return)


def suggestions(selector) -> list[str]:
    if not selector.completer_.popup().isVisible():
        return []
    model = selector.completer_.completionModel()
    return [model.index(row, 0).data().split("\n")[0] for row in range(model.rowCount())]


# --- Choosing -------------------------------------------------------------------------------------


def test_nodes_with_the_same_hostname_have_different_ports(page, app):
    assert entries(page.host_input)[:2] == ["RMAP Backbone 1", "RMAP Backbone 2"]
    assert entries(page.host_input)[-1] == CUSTOM
    for name, port in (
        ("RMAP Backbone 1", "4242"),
        ("RMAP Backbone 2", "4343"),
        ("RMAP Backbone 1", "4242"),
    ):
        choose(page.host_input, name)
        assert (page.host_input.text(), page.port_input.text()) == ("rmap.world", port)
    assert not app.settings.current.tcp_enabled  # Nothing is saved before "Apply settings".
    assert not page.restart_notice.isVisible()
    page.apply_button.click()
    settings = app.settings.current
    assert (settings.tcp_enabled, settings.tcp_host, settings.tcp_port) == (
        True,
        "rmap.world",
        4242,
    )
    assert page.restart_notice.isVisible()


def test_port_of_a_chosen_node_can_be_changed(page, app, qtbot):
    choose(page.host_input, "RMAP Backbone 2")
    page.port_input.selectAll()
    qtbot.keyClicks(page.port_input, "5555")
    line = page.host_input.lineEdit()
    line.setFocus()
    qtbot.keyClick(line, Qt.Key.Key_End)
    page.apply_button.click()
    assert app.settings.current.tcp_port == 5555
    assert page.port_input.text() == "5555"


def test_custom_address_clears_only_the_hostname(page, qtbot):
    choose(page.host_input, "RMAP Backbone 2")
    choose(page.host_input, CUSTOM)
    assert (page.host_input.text(), page.port_input.text()) == ("", "4343")
    # The text field of a combo box passes the focus on to the combo box.
    assert page.host_input.lineEdit().focusProxy() is page.host_input
    qtbot.waitUntil(lambda: page.window().focusWidget() is page.host_input)
    qtbot.keyClicks(page.host_input, "mine.example.org")
    assert page.host_input.text() == "mine.example.org"


# --- Typing ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Tab])
def test_typed_hostname_of_a_node_keeps_the_port(page, app, qtbot, key):
    page.port_input.setText("4343")
    line = page.host_input.lineEdit()
    line.setFocus()
    qtbot.keyClicks(line, "rmap.world")
    popup = page.host_input.completer_.popup()
    if popup.isVisible():
        qtbot.keyClick(popup, Qt.Key.Key_Escape)
    qtbot.keyClick(line, key)
    assert (page.host_input.text(), page.port_input.text()) == ("rmap.world", "4343")
    page.apply_button.click()
    assert app.settings.current.tcp_port == 4343


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("rmap", ["RMAP Backbone 1", "RMAP Backbone 2"]),
        ("BACKBONE 2", ["RMAP Backbone 2"]),
        ("nepamesh.com", ["NEPAMesh"]),
        ("chicagoland reticulum network", ["Chicagoland Reticulum"]),
        ("my-own-server.example.org", []),
    ],
)
def test_suggestions_come_from_name_hostname_and_operator(page, qtbot, text, found):
    line = page.host_input.lineEdit()
    line.setFocus()
    qtbot.keyClicks(line, text)
    assert suggestions(page.host_input) == found
    assert page.host_input.text() == text  # What was typed is never replaced.
    assert page.port_input.text() == ""


def test_suggestion_fills_both_fields_only_when_it_is_accepted(page, qtbot):
    line = page.host_input.lineEdit()
    line.setFocus()
    qtbot.keyClicks(line, "rm")
    popup = page.host_input.completer_.popup()
    qtbot.keyClicks(popup, "ap")  # The list has the keyboard, but typing goes on.
    qtbot.keyClick(popup, Qt.Key.Key_Down)
    qtbot.keyClick(popup, Qt.Key.Key_Down)
    assert (page.host_input.text(), page.port_input.text()) == ("rmap", "")
    qtbot.keyClick(popup, Qt.Key.Key_Return)
    assert (page.host_input.text(), page.port_input.text()) == ("rmap.world", "4343")


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("  node.example.org  ", "node.example.org"),
        ("192.168.1.10", "192.168.1.10"),
        ("localhost", "localhost"),
        ("2001:db8::1", "2001:db8::1"),
        ("[2001:DB8::1]", "2001:db8::1"),
    ],
)
def test_own_address_is_saved_and_shown_again(open_page, app, typed, stored):
    page = open_page()
    page.tcp_checkbox.setChecked(True)
    page.host_input.setText(typed)
    page.port_input.setText(" 5000 ")
    page.apply_button.click()
    assert (app.settings.current.tcp_host, app.settings.current.tcp_port) == (stored, 5000)
    page = open_page()
    assert (page.host_input.text(), page.port_input.text()) == (stored, "5000")


@pytest.mark.parametrize(
    ("host", "port", "message"),
    [
        ("", "4242", "Enter the hostname"),
        ("not a host", "4242", "hostname is not valid"),
        ("https://rmap.world", "4242", "hostname is not valid"),
        ("rmap.world:4242", "4242", "hostname is not valid"),
        ("999.1.1.1", "4242", "IP address is not valid"),
        ("x\nenable_transport = Yes", "4242", "hostname is not valid"),
        ("rmap.world", "", "must be a number"),
        ("rmap.world", "0", "between 1 and 65535"),
        ("rmap.world", "65536", "between 1 and 65535"),
    ],
)
def test_invalid_input_is_explained_and_not_saved(page, app, host, port, message):
    page.host_input.setText(host)
    page.port_input.setText(port)
    page.apply_button.click()
    assert message in page.network_note.text()
    assert not app.settings.current.tcp_enabled


# --- Existing settings ----------------------------------------------------------------------------


@pytest.mark.parametrize("enabled", [True, False])
def test_existing_endpoint_is_shown_unchanged(open_page, app, enabled):
    app.update_settings(tcp_enabled=True, tcp_host="old.example.org", tcp_port=7000)
    page = open_page(tcp_enabled=enabled)
    assert (page.host_input.text(), page.port_input.text()) == ("old.example.org", "7000")
    assert page.host_input.isEnabled() == page.port_input.isEnabled() == enabled
    assert app.settings.current.tcp_enabled == enabled


def test_without_the_list_every_address_can_still_be_typed(open_page, app, monkeypatch):
    monkeypatch.setattr(network_page, "load_public_nodes", list)
    page = open_page()
    page.tcp_checkbox.setChecked(True)
    assert entries(page.host_input) == [CUSTOM]
    page.host_input.setText("my.example.org")
    page.port_input.setText("1234")
    page.apply_button.click()
    assert app.settings.current.tcp_host == "my.example.org"


def test_wheel_and_arrow_keys_do_not_change_the_address(page, qtbot):
    page.host_input.setText("my.example.org")
    page.port_input.setText("1")
    line = page.host_input.lineEdit()
    qtbot.keyClick(line, Qt.Key.Key_Down)
    assert page.host_input.view().isVisible()
    qtbot.keyClick(page.host_input.view(), Qt.Key.Key_Escape)
    assert (page.host_input.text(), page.port_input.text()) == ("my.example.org", "1")


def test_long_list_can_be_scrolled(qtbot):
    nodes = [
        PublicNode(f"n{i}", f"Node {i}", f"n{i}.example.org", 1, "X", "https://x")
        for i in range(60)
    ]
    window = QMainWindow()
    qtbot.addWidget(window)
    selector = NodeSelector(nodes)
    window.setCentralWidget(selector)
    window.show()
    selector.showPopup()
    view = selector.view()
    assert view.verticalScrollBar().maximum() > 0
    assert view.height() < 600
    selector.hidePopup()


# --- Connection test ------------------------------------------------------------------------------


class FakeCheck:
    started: "FakeCheck | None" = None

    def __init__(self, host, port, report, timeout, connect):
        self.target, self.report, self.cancelled = (host, port), report, False
        self.timeout, self.connect, self.problem = timeout, connect, None

    def start(self):
        FakeCheck.started = self

    def cancel(self):
        self.cancelled = True


def test_connection_test_uses_only_the_visible_endpoint(page, app, qtbot, monkeypatch):
    monkeypatch.setattr(network_page, "EndpointCheck", FakeCheck)
    page.host_input.setText("bad host")
    page.test_button.click()
    assert "hostname is not valid" in page.test_note.text() and FakeCheck.started is None

    choose(page.host_input, "RMAP Backbone 2")
    assert page.test_note.text() == "" and FakeCheck.started is None
    page.test_button.click()
    check = FakeCheck.started
    assert check.target == ("rmap.world", 4343)
    assert page.test_note.text() == "Testing connection..."
    check.report(check, EndpointResult.REFUSED)
    qtbot.waitUntil(lambda: page.test_note.text() == "Connection refused")

    page.test_button.click()
    check = FakeCheck.started
    check.report(check, EndpointResult.REACHABLE)
    qtbot.waitUntil(lambda: page.test_note.text().startswith("TCP endpoint reachable"))
    assert "does not prove" in page.test_note.text()
    assert not app.settings.current.tcp_enabled  # The test changes no settings.


def test_result_for_an_old_address_is_not_shown(page, qtbot, monkeypatch):
    monkeypatch.setattr(network_page, "EndpointCheck", FakeCheck)
    page.host_input.setText("one.example.org")
    page.port_input.setText("1")
    page.test_button.click()
    check = FakeCheck.started
    check.report(check, EndpointResult.REACHABLE)  # Is on its way to the Qt thread.
    page.host_input.setText("two.example.org")
    qtbot.wait(50)
    assert check.cancelled
    assert page.test_note.text() == ""


# --- Other modes ----------------------------------------------------------------------------------


def test_field_contains_no_list_outside_the_public_mode(app, show):
    """The pages of private networks and of Local Only never create the selector."""
    from hermit.models.network_profile import ConnectionType

    app.profiles.select(
        app.profiles.join_private(
            name="Friends",
            network_id="friends",
            password="some-password",
            connection=ConnectionType.TCP_CLIENT,
            user_name="Me",
            host="10.0.0.1",
            port=4242,
        ).id
    )
    app.network_profile = app.profiles.selected
    window = show(app)
    window.open_settings()
    page = window.settings_dialog.network
    assert page.findChildren(NodeSelector) == []
    assert type(page.host_input) is QLineEdit and page.host_input.completer() is None
    texts = [child.text() for child in page.findChildren(QLineEdit)]
    assert "rmap.world" not in texts
