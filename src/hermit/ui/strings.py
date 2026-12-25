"""All texts of the interface in one place, as preparation for translations."""

from hermit.models.message import DeliveryStatus
from hermit.models.network import NetworkState, NetworkStatus, TcpState

# General
CANCEL = "Cancel"
COPY_ADDRESS = "Copy address"
COPIED = "Address copied"
SAVE = "Save"
SAVED = "Saved."

# Onboarding
WELCOME = "Welcome to Hermit"
TAGLINE = "Private communication over Reticulum."
CHOOSE_NAME = "Choose a display name"
CREATE_IDENTITY = "Create Identity"
IDENTITY_IS_LOCAL = "Your identity is generated and stored on this device."
NAME_IS_PUBLIC = "The name is announced to the network together with your address."
YOUR_ADDRESS = "Your LXMF address"
SHARE_ADDRESS = "Others need this address to write to you. You can always find it in the settings."
CONTINUE = "Continue"

# Sidebar
SEARCH = "Search"
NEW_CONTACT = "New contact"
SETTINGS = "Settings"
YOU = "You: "
NO_CONVERSATIONS = "No contacts yet"
NO_SEARCH_RESULTS = "Nothing found"
REQUEST_TAG = "Request"
CONVERSATION_LIST = "Conversations"

# Chat
EMPTY_STATE = "Select a conversation or add a contact."
TYPE_MESSAGE = "Type a message…"
SEND = "Send message (Enter)"
RETRY = "Retry"
NEW_MESSAGES = "New messages"
LOAD_EARLIER = "Show earlier messages"
EDIT_CONTACT = "Edit name"
DELETE_CONTACT = "Remove contact"
DELETE_CONVERSATION = "Delete conversation"
ADD_TO_CONTACTS = "Add to contacts"
NOT_A_CONTACT = "This address is not in your contacts. Add it to reply."
REQUEST_INTRO = "This sender is not in your contacts."
REQUEST_CLAIM = "They call themselves “{name}”. Anyone can choose any name, so check the address."
ACCEPT = "Accept"
IGNORE = "Ignore"
TODAY = "Today"
YESTERDAY = "Yesterday"
INVALID_SIGNATURE = "A message with an invalid signature was discarded."

DELIVERY = {
    DeliveryStatus.PENDING: "Waiting to send",
    DeliveryStatus.DISCOVERING: "Searching for recipient",
    DeliveryStatus.SENDING: "Sending message",
    DeliveryStatus.DELIVERED: "Delivered",
    DeliveryStatus.FAILED: "Delivery failed",
    DeliveryStatus.UNKNOWN: "Delivery status unknown",
}
RETRY_UNKNOWN_TITLE = "Send this message again?"
RETRY_UNKNOWN_TEXT = (
    "The recipient may already have received this message. Hermit repeats it with the same "
    "message ID, so most LXMF applications will not show it twice. This is not guaranteed."
)
SEND_AGAIN = "Send again"

# Contact dialogs
ADD_CONTACT = "Add contact"
ADD = "Add"
CONTACT_NAME = "Name"
CONTACT_NAME_HINT = "Only visible to you"
LXMF_ADDRESS = "LXMF address"
LXMF_ADDRESS_HINT = "32 hexadecimal characters"
DELETE_TITLE = "Remove {name}?"
DELETE_TEXT = "The contact is removed from this device. You can add the address again later."
DELETE_HISTORY = "Also delete the message history permanently"
REMOVE = "Remove"
DELETE_CONVERSATION_TITLE = "Delete this conversation?"
DELETE_CONVERSATION_TEXT = "Its messages are permanently deleted from this device."
DELETE = "Delete"
IGNORE_TITLE = "Ignore this sender?"
IGNORE_TEXT = (
    "Further messages from this address are discarded. The sender is not told, and may still "
    "see them as delivered. To undo this, add the address as a contact."
)

# Settings
SECTION_PROFILE = "Profile"
SECTION_NETWORK = "Network"
SECTION_APPEARANCE = "Appearance"
SECTION_ABOUT = "About"
DISPLAY_NAME = "Display name"
DISPLAY_NAME_HINT = "Visible to everybody who receives your announcements."
IDENTITY_HASH = "Identity hash"
IDENTITY_NOTE = (
    "The identity hash identifies your key pair. It is not an address and cannot receive "
    "messages. Give others the LXMF address."
)
LAN_ENABLE = "Enable local network discovery"
LAN_HINT = "Finds other Reticulum nodes on the same Wi-Fi or Ethernet network."
TCP_ENABLE = "Enable TCP connection"
TCP_HINT = "Connects to a Reticulum endpoint that you trust, for example over the Internet."
TCP_HOST = "Hostname or IP address"
TCP_PORT = "Port"
APPLY = "Apply settings"
RESTART_NOTICE = "Restart Hermit to use the changed network settings."
ANNOUNCE = "Announce identity"
ANNOUNCE_HINT = "Publishes your address and display name on all connected networks."
ANNOUNCED = "Announced."
CONNECTION_STATUS = "Connection status"
LAST_ERROR = "Last connection error"
NONE = "None"
GRAIN = "Film grain texture"
GRAIN_HINT = "A static, fine texture on the background."
REDUCE_MOTION = "Reduce motion"
REDUCE_MOTION_HINT = (
    "Replaces the startup animation with a short fade, and turns off the effect of the start "
    "screens."
)
STARTUP_ANIMATION = "Show startup animation"
STARTUP_ANIMATION_HINT = (
    "Plays once when Hermit starts. Press Esc or Enter, or click, to skip it. The connection in "
    "the animation is symbolic and does not show the state of the network."
)
DATA_DIRECTORY = "Application data"
OPEN_DATA_DIRECTORY = "Open data directory"
EXPERIMENTAL = (
    "Hermit is experimental software. It has not been audited. Messages are encrypted in "
    "transit, but the message history on this device is not encrypted."
)

# Start-up errors
CANNOT_START = "Hermit cannot start"
STARTING = "Hermit is starting"
STILL_STARTING = "Opening your profile…"
UNEXPECTED_ERROR = "Something unexpected went wrong. Details are in the log file."

_HEADLINES = {
    NetworkState.INITIALIZING: "Starting network",
    NetworkState.LOCAL_ACTIVE: "Local network active",
    NetworkState.TCP_CONNECTING: "TCP connecting",
    NetworkState.TCP_CONNECTED: "TCP connected",
    NetworkState.TCP_DISCONNECTED: "TCP disconnected",
    NetworkState.UNAVAILABLE: "Network unavailable",
    NetworkState.ERROR: "Network error",
}
PREPARING_ADDRESS = "Preparing your address. This happens once."


def network_headline(status: NetworkStatus) -> str:
    return _HEADLINES[status.headline]


def network_detail(status: NetworkStatus) -> str:
    """One line that explains what the headline is based on."""
    headline = status.headline
    if headline is NetworkState.INITIALIZING:
        return "Contacts and history are available"
    if status.error:
        return status.error
    if status.has_interface and not status.address_ready:
        return PREPARING_ADDRESS
    parts = []
    if headline is NetworkState.TCP_CONNECTED and status.tcp.endpoint:
        parts.append(status.tcp.endpoint)
    if status.lan.active:
        parts.append(lan_peers(status.lan.peers))
        if status.tcp.state is TcpState.DISCONNECTED:
            parts.append("TCP disconnected")
        elif status.tcp.state is TcpState.CONNECTING:
            parts.append("TCP connecting")
    elif headline is not NetworkState.TCP_CONNECTED:
        parts.append(
            status.tcp.last_error
            or status.lan.problem
            or status.tcp.endpoint
            or "No connection is enabled"
        )
    return " · ".join(parts)


def lan_peers(count: int) -> str:
    if count == 0:
        return "No other nodes found yet"
    return "1 node nearby" if count == 1 else f"{count} nodes nearby"


def route_text(identity_known: bool, hops: int | None) -> str:
    """Describe the route to a contact without suggesting that they are online."""
    if hops is not None:
        return "Direct route known" if hops <= 1 else f"Route known, {hops} hops"
    return "Identity known, no route yet" if identity_known else "Not discovered yet"


def quarantine_text(count: int) -> str:
    if count == 1:
        return "1 message is held back until its sender is verified"
    return f"{count} messages are held back until their senders are verified"
