"""The navigation and the Discovery page. The announcements are invented, nothing is sent."""

import itertools
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible, QAccessibleActionInterface, QGuiApplication

from fakes import ALICE, BOB, incoming
from hermit.core.events import DiscoveryChanged
from hermit.models.contact import ContactState
from hermit.models.discovery import AnnouncedPeer, DiscoveredPeer, PeerFilter, PeerOrder
from hermit.models.network import NetworkPhase, NetworkStatus, TcpState, TcpStatus
from hermit.ui import strings
from hermit.ui.components.peer_list import PeerEntry, select_entries
from hermit.ui.dialogs import ConfirmDialog, ContactDialog
from hermit.ui.main_window import Tab
from hermit.ui.settings_dialog import PRIVACY

LEFT = Qt.MouseButton.LeftButton
CAROL = "33" * 16
_ticks = itertools.count()
MARKUP = '<b>Anna</b> <img src="http://x.invalid/a.png">'


def announce(app, address: str, name: str | None = None, hops: int | None = 2) -> None:
    ticks = next(_ticks) / 1000  # The clock of Windows can stand still between two calls.
    app.discovery._now = lambda: time.time() + ticks
    app.discovery.heard(AnnouncedPeer(address, name, hops, "TCP"))


@pytest.fixture
def view(window):
    window.workspace.sidebar.tabs[Tab.DISCOVERY].click()
    assert window.workspace.discovery.isVisible()
    return window.workspace.discovery


def shown(view) -> list[str]:
    return [entry.address for entry in view.list.entries]


def dialog(window, kind):
    found = [d for d in window.findChildren(kind) if d.isVisible()]
    assert len(found) == 1, found
    return found[0]


# --- Navigation -----------------------------------------------------------------------------------


def test_navigation_returns_to_the_open_conversation(window, app):
    app.contacts.add("Alice", ALICE)
    workspace = window.workspace
    workspace.refresh_conversations()
    workspace.open_conversation(ALICE)
    chat = workspace.chat
    chat.composer.set_text("half a sentence")

    workspace.sidebar.tabs[Tab.DISCOVERY].click()
    assert not chat.isVisible() and workspace.discovery.isVisible()
    workspace.sidebar.tabs[Tab.MESSAGES].click()
    assert chat.isVisible() and chat.address == ALICE
    assert chat.composer.text() == "half a sentence"


def toggle_like_a_screen_reader(button) -> None:
    actions = QAccessible.queryAccessibleInterface(button).actionInterface()
    actions.doAction(QAccessibleActionInterface.toggleAction())


def test_sections_and_filters_work_with_a_screen_reader(window, app):
    announce(app, ALICE)
    view, tabs = window.workspace.discovery, window.workspace.sidebar.tabs
    toggle_like_a_screen_reader(tabs[Tab.DISCOVERY])
    assert view.isVisible() and not tabs[Tab.MESSAGES].isChecked()
    app.events.publish(DiscoveryChanged())
    assert shown(view) == [ALICE]
    toggle_like_a_screen_reader(view.filter_buttons[PeerFilter.CONTACTS])
    assert shown(view) == []
    toggle_like_a_screen_reader(tabs[Tab.MESSAGES])
    assert not view.isVisible()


def test_contacts_are_listed_by_name_and_open_a_conversation(window, app, qtbot):
    app.contacts.add("Zoe", ALICE)
    app.contacts.add("anna", BOB)
    app.messaging.handle_incoming(incoming(CAROL))  # Only a request, so not a contact.
    workspace = window.workspace
    workspace.refresh_conversations()
    sidebar = workspace.sidebar
    sidebar.tabs[Tab.CONTACTS].click()
    contacts = sidebar.contacts
    assert contacts.isVisible() and not sidebar.conversations.isVisible()
    assert [contacts.item(i).text() for i in range(contacts.count())] == ["anna", "Zoe"]

    rect = contacts.visualItemRect(contacts.item(1))
    qtbot.mouseClick(contacts.viewport(), LEFT, pos=rect.center())
    assert workspace.chat.address == ALICE and workspace.chat.composer.edit.hasFocus()

    sidebar.search.setText("ANN")
    assert [contacts.item(i).text() for i in range(contacts.count())] == ["anna"]
    sidebar.search.setText("nobody")
    assert sidebar.empty.isVisible() and sidebar.empty.text() == strings.NO_SEARCH_RESULTS


def test_opening_a_conversation_leaves_discovery(window, app, view):
    app.contacts.add("Alice", ALICE)
    window.workspace.refresh_conversations()
    window.workspace.open_conversation(ALICE)
    assert not view.isVisible() and window.workspace.sidebar.tab is Tab.MESSAGES


# --- List -----------------------------------------------------------------------------------------


def test_announced_users_appear_without_a_restart(view, app, qtbot):
    assert view.empty_title.text() == strings.NOBODY_DISCOVERED
    announce(app, ALICE, "Alice")
    announce(app, BOB)
    app.events.publish(DiscoveryChanged())
    qtbot.waitUntil(lambda: shown(view) == [BOB, ALICE])
    assert view.count.text() == "2 peers"
    assert view.list.entries[0].name == strings.UNNAMED_PEER


def test_names_from_the_network_are_only_text(view, app):
    announce(app, ALICE, MARKUP)
    view.refresh()
    view.list.select(ALICE)
    assert view.details.name.text() == MARKUP
    assert view.details.name.textFormat() is Qt.TextFormat.PlainText
    assert "&lt;b&gt;" in view.details.name.toolTip()


def test_search_filters_and_blocked_users(view, app):
    app.contacts.add("My friend", ALICE)
    announce(app, ALICE, "Alice")
    announce(app, BOB, "Bob")
    announce(app, CAROL, "Carol")
    app.contacts.block(CAROL)
    view.refresh()
    assert set(shown(view)) == {ALICE, BOB} and view.count.text() == "2 peers"

    view.filter_buttons[PeerFilter.CONTACTS].click()
    assert shown(view) == [ALICE]
    view.filter_buttons[PeerFilter.UNKNOWN].click()
    assert shown(view) == [BOB]
    view.filter_buttons[PeerFilter.BLOCKED].click()
    assert shown(view) == [CAROL]
    view.filter_buttons[PeerFilter.ALL].click()
    view.search.setText("friend")
    assert shown(view) == [ALICE] and view.count.text() == "1 of 2 peers"
    view.search.setText(BOB[:8].upper())
    assert shown(view) == [BOB]
    view.search.setText("nobody")
    assert view.empty_title.text() == strings.NOBODY_MATCHES


def test_details_show_only_what_is_known(view, app, window):
    announce(app, ALICE, "Alice", hops=None)
    view.refresh()
    view.list.select(ALICE)
    details = view.details
    assert details.isVisible() and details.address_label.text() == ALICE
    assert details.value(strings.ROUTE_DISTANCE) == strings.UNKNOWN
    assert details.value(strings.VERIFICATION) == "Not verified"
    assert details.value(strings.CONTACT_STATUS) == "Not a contact"
    assert details.value(strings.NETWORK_NAME_ROW) == "Public Reticulum"
    details.copy_button.click()
    assert QGuiApplication.clipboard().text() == ALICE
    details.close_button.click()
    assert not details.isVisible() and view.list.isVisible()

    window.resize(window.minimumSize())  # There is no room for both beside the sidebar.
    view.list.select(ALICE)
    assert details.isVisible() and not view.overview.isVisible()
    details.close_button.click()
    assert view.overview.isVisible()


def test_actions_in_the_details(view, app, window):
    announce(app, ALICE, "Alice")
    announce(app, BOB, "Bob")
    view.refresh()
    view.list.select(ALICE)
    view.details.contact_button.click()
    form = dialog(window, ContactDialog)
    assert form.name_input.text() == "Alice" and form.address_input.isReadOnly()
    form.confirm_button.click()
    assert app.contacts.get(ALICE).display_name == "Alice"
    view.refresh()
    assert view.details.value(strings.CONTACT_STATUS) == "In your contacts"
    assert not view.details.contact_button.isVisible()

    view.list.select(BOB)
    view.details.block_button.click()
    dialog(window, ConfirmDialog).confirm_button.click()
    assert app.contacts.blocked_addresses() == [BOB]
    view.refresh()
    assert BOB not in shown(view) and not view.details.message_button.isEnabled()
    view.details.block_button.click()
    assert app.contacts.blocked_addresses() == []

    view.details.remove_button.click()
    view.refresh()
    assert shown(view) == [ALICE] and not view.details.isVisible()


def test_switched_off_discovery_leads_to_the_setting(view, app, window):
    app.update_settings(discovery_enabled=False)
    announce(app, ALICE, "Alice")
    view.refresh()
    assert view.empty_title.text() == strings.DISCOVERY_IS_OFF
    view.privacy_button.click()
    settings = window.settings_dialog
    assert settings.pages.currentIndex() == PRIVACY
    settings.privacy.discovery_checkbox.click()
    announce(app, ALICE, "Alice")
    settings.close()
    assert shown(view) == [ALICE]


# --- Writing to somebody --------------------------------------------------------------------------


def test_first_message_to_a_discovered_user(view, app, window, qtbot):
    announce(app, ALICE, "Alice")
    view.refresh()
    view.list.select(ALICE)
    view.details.message_button.click()
    chat = window.workspace.chat
    assert chat.isVisible() and chat.address == ALICE
    assert chat.banner_text.text() == strings.NEW_CONVERSATION_NOTE
    assert chat.composer.isVisible() and not chat.delete_button.isVisible()
    assert app.contacts.get(ALICE) is None  # Opening a conversation saves nothing.
    assert app.transport.submissions == []

    chat.composer.set_text("Hello")
    qtbot.mouseClick(chat.composer.send, LEFT)
    contact = app.contacts.get(ALICE)
    assert contact.state is ContactState.ACCEPTED
    assert contact.display_name != "Alice"  # A name from the network proves nothing.
    assert [m.content for m in app.messaging.history(ALICE, 5)] == ["Hello"]
    qtbot.waitUntil(lambda: not chat.banner.isVisible())
    assert chat.delete_button.isVisible()


def test_new_conversation_ends_without_a_trace(view, app, window):
    app.contacts.add("Bob", BOB)
    window.workspace.refresh_conversations()
    window.workspace.write_to(ALICE)
    window.workspace.open_conversation(BOB)
    assert app.contacts.get(ALICE) is None
    window.workspace.open_conversation(ALICE)  # Only a deliberate decision opens a stranger.
    assert window.workspace.chat.address is None


# --- Selection without the interface --------------------------------------------------------------


def entry(address: str, name: str, *, seen: float, first: float = 0.0, hops=None, count=1):
    return PeerEntry(DiscoveredPeer(address, name, first, seen, count, hops))


def test_order_of_the_entries():
    now = 10_000.0
    entries = [
        entry(ALICE, "beta", seen=9_990, first=5, hops=3, count=1),
        entry(BOB, "Alpha", seen=5_000, first=9, hops=None, count=7),
        entry(CAROL, "gamma", seen=9_000, first=1, hops=1, count=2),
    ]

    def order(by: PeerOrder) -> list[str]:
        chosen = select_entries(entries, "", PeerFilter.ALL, by, now, hide_blocked=True)
        return [e.address for e in chosen]

    assert order(PeerOrder.LAST_ANNOUNCED) == [ALICE, CAROL, BOB]
    assert order(PeerOrder.FIRST_SEEN) == [BOB, ALICE, CAROL]
    assert order(PeerOrder.NAME) == [BOB, ALICE, CAROL]
    assert order(PeerOrder.HOPS) == [CAROL, ALICE, BOB]  # An unknown distance comes last.
    assert order(PeerOrder.COUNT) == [BOB, CAROL, ALICE]
    recent = select_entries(entries, "", PeerFilter.RECENT, PeerOrder.NAME, now, hide_blocked=True)
    assert [e.address for e in recent] == [ALICE, CAROL]


def test_many_users_do_not_block_the_window(view, app, qtbot):
    app.update_settings(discovery_limit=10_000)
    for number in range(5_000):
        announce(app, f"{number:032x}", f"User {number}")
    started = time.monotonic()
    view.refresh()
    view.search.setText("User 49")
    assert time.monotonic() - started < 1.5
    assert len(shown(view)) == sum("49" in str(number) for number in range(5_000))


def test_announcing_from_discovery_needs_a_connection(view, window):
    assert not view.announce.button.isEnabled()
    connected = NetworkStatus(
        NetworkPhase.RUNNING, tcp=TcpStatus(TcpState.CONNECTED), address_ready=True
    )
    window.workspace.set_status(connected)
    assert view.announce.button.isEnabled()
    assert view.announce_state.text() == "Automatic announcements: Off"
