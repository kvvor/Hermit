"""All texts of the interface in one place, as preparation for translations."""

from hermit.config.settings import MessagePolicy
from hermit.core.endpoint_check import EndpointResult
from hermit.models.group import Group, GroupState, MemberState
from hermit.models.message import DeliveryStatus, GroupProgress
from hermit.models.network import Membership, NetworkState, NetworkStatus, TcpState
from hermit.models.network_profile import (
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    ProfileState,
)

# General
CANCEL = "Cancel"
DONE = "Done"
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
NEW_CONVERSATION = "New conversation"
NEW_CONTACT = "New contact"
NEW_GROUP = "New group"
SETTINGS = "Settings"
YOU = "You: "
NO_CONVERSATIONS = "No contacts yet"
NO_SEARCH_RESULTS = "Nothing found"
REQUEST_TAG = "Request"
GROUP_TAGS = {
    GroupState.INVITED: "Invitation",
    GroupState.JOINING: "Joining",
    GroupState.LEFT: "Left",
    GroupState.REMOVED: "Removed",
    GroupState.CLOSED: "Closed",
}
CONVERSATION_LIST = "Conversations"

# Chat
EMPTY_STATE = "Select a conversation, add a contact or create a group."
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
READ = "Read"
DELIVERY_TOOLTIPS = {
    DeliveryStatus.PENDING: "Waiting to send.",
    DeliveryStatus.DISCOVERING: "Searching for recipient.",
    DeliveryStatus.SENDING: "Sending.",
    DeliveryStatus.DELIVERED: "Delivered.",
    DeliveryStatus.FAILED: "Delivery failed.",
    DeliveryStatus.UNKNOWN: "It is not known whether the message has arrived.",
}
DELIVERY_CONFIRMED = "Delivered. Confirmed: {time}."
#: Deliberately not "read at": the other side does not tell when that was.
RECEIPT_RECEIVED = "Read. Receipt received: {time}."
RECEIPTS_UNAVAILABLE = "Read receipts unavailable: the other program does not support them."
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
    "The sender is blocked: further messages from this address are discarded. The sender is not "
    "told, and may still see them as delivered. To undo this, open Settings, Privacy, Blocked "
    "users."
)
BLOCK = "Block"
BLOCK_TITLE = "Block {name}?"
BLOCK_TEXT = (
    "Everything from this address is discarded, and the conversation is hidden. In common groups "
    "you do not see each other's messages. The other side is not told. The conversation comes "
    "back if you unblock the address in the privacy settings."
)

# Groups
CREATE_GROUP = "Create group"
GROUP = "Group"
GROUP_NAME = "Group name"
GROUP_NAME_HINT = "For example: Friends"
GROUP_INFO = "Members and group settings"
GROUP_IS_FULL = "The group has the maximum number of members and invitations."
CONTACTS = "Contacts"
SEARCH_CONTACTS = "Search contacts"
NOBODY_TO_INVITE = "There is no contact that you can invite. Add a contact first."
INVITATION_NOTE = (
    "Everybody you select gets an invitation, and nobody is added without accepting it. All "
    "members can see the names and addresses of all members."
)
MEMBERS = "Members"
MEMBERS_COUNT = "Members ({count})"
MEMBER = "Member"
OWNER = "Owner"
THIS_IS_YOU = "{name} (you)"
INVITATIONS = "Invitations"
INVITE = "Invite"
INVITE_CONTACTS = "Invite contacts"
SEND_INVITATIONS = "Send invitations"
INVITATION_NOT_DELIVERED = "Invitation not delivered yet"
INVITATION_STATES = {
    MemberState.INVITED: "Invitation delivered, no answer yet",
    MemberState.DECLINED: "Declined the invitation",
    MemberState.EXPIRED: "Could not be reached for 30 days",
    MemberState.UNSUPPORTED: "Does not support groups, or does not accept your invitations",
}
INVITED_YOU = "{name} invited you to {group}"
JOINING_REVEALS = (
    "If you accept, all present and future members of this group see your name and your "
    "messaging address, and they can send you messages in the group. You will also see theirs. "
    "You can leave at any time, but nobody forgets your address then."
)
DECLINE = "Decline"
RENAME = "Rename"
RENAME_GROUP = "Rename group"
REMOVE_MEMBER_TITLE = "Remove {name} from this group?"
REMOVE_MEMBER_TEXT = (
    "Every member stops sending to them as soon as their Hermit has received this change. "
    "Members who are offline now will learn it later. Messages that were already delivered "
    "cannot be taken back."
)
LEAVE_GROUP = "Leave group"
LEAVE_GROUP_TITLE = "Leave {name}?"
LEAVE_GROUP_TEXT = (
    "You get no more messages of this group, and the members are told. The messages on this "
    "computer stay. To come back, you need a new invitation."
)
CLOSE_GROUP = "Close group"
CLOSE_GROUP_TITLE = "Close {name} for everybody?"
CLOSE_GROUP_TEXT = (
    "Nobody can write in this group any more, and it cannot be opened again. The messages stay "
    "on the computers of the members."
)
INFO = "Info"
MESSAGE_INFO = "Message info"
MESSAGE_SUMMARY = "Written: {time}\n{progress}"
RECIPIENTS = "Recipients"
RETRY_FAILED = "Retry"
MISSING_RECEIPT_NOTE = (
    "A missing read receipt does not mean that a message was not read. Every member decides "
    "whether receipts are sent."
)
GROUP_PROGRESS_TOOLTIP = "Confirmed deliveries and read receipts of all recipients. {hint}"
GROUP_PROGRESS_HINT = "Select Info to see every recipient."

# Settings
SECTION_PROFILE = "Profile"
SECTION_NETWORK = "Network"
SECTION_PRIVACY = "Privacy"
SECTION_APPEARANCE = "Appearance"
SECTION_ABOUT = "About"
DISPLAY_NAME = "Display name"
DISPLAY_NAME_HINT = "Visible to everybody who receives your announcements."
IDENTITY_HASH = "Identity hash"
IDENTITY_NOTE = (
    "The identity hash identifies your key pair. It is not an address and cannot receive "
    "messages. Give others the LXMF address."
)
SHOW_PASSWORD = "Show password"
HIDE_PASSWORD = "Hide password"

# Network page
ACTIVE_NETWORK = "Active network"
NETWORK_MODE = "Network mode"
MODES = {
    NetworkMode.PUBLIC: "Public Network",
    NetworkMode.PRIVATE: "Private Network",
    NetworkMode.LOCAL_ONLY: "Local Only",
}
MODE_TAGS = {
    NetworkMode.PUBLIC: "Public",
    NetworkMode.PRIVATE: "Private",
    NetworkMode.LOCAL_ONLY: "Local",
}
MODE_HINTS = {
    NetworkMode.PUBLIC: "Connect to the public Reticulum network.",
    NetworkMode.PRIVATE: "Communicate inside an isolated network.",
    NetworkMode.LOCAL_ONLY: "Use local network interfaces.",
}
NETWORK_PROFILES = "Network profiles"
CREATE_NETWORK = "Create Network"
JOIN_NETWORK = "Join Network"
MANAGE_PROFILES = "Manage Profiles"
CONNECTION_SETTINGS = "Connection settings"
ADVANCED = "Advanced"
SWITCH_NETWORK = "Restart and switch"
SWITCH_TEXT = (
    "Hermit restarts to open “{name}”. Every network has its own address, contacts and "
    "messages. Those of “{current}” are kept and appear again when you switch back."
)
NO_PRIVATE_NETWORK = (
    "You have no private network yet. Create one, or join the network of somebody you know."
)
RESTART_NOW = "Restart now"
LOCAL_ONLY_NOTE = (
    "Hermit uses no TCP connection here. This is not an isolated network: messages are "
    "encrypted, but anybody on the local network can take part, and another Reticulum node on it "
    "may forward traffic to other networks. Only a private network is protected with a password."
)
LOCAL_ONLY_TITLE = "Create a Local Only profile"
LOCAL_ONLY_TEXT = (
    "Hermit creates a separate identity with its own address and contacts, and uses only local "
    "network interfaces with it."
)
CREATE_AND_SWITCH = "Create and switch"

# Privacy
WHO_CAN_MESSAGE = "Who can message me"
POLICIES = {
    MessagePolicy.EVERYONE: "Everyone",
    MessagePolicy.REQUESTS: "Message requests",
    MessagePolicy.CONTACTS: "Contacts only",
}
POLICY_HINTS = {
    MessagePolicy.EVERYONE: "Messages of unknown senders appear at once. The senders are added to "
    "your contacts under their address.",
    MessagePolicy.REQUESTS: "You decide about every unknown sender before you can answer.",
    MessagePolicy.CONTACTS: "Messages and invitations of unknown senders are discarded without a "
    "notification. Members of your groups can still write in the group.",
}
FILTER_NOTE = (
    "Hermit filters messages after they have reached this computer. Senders are not told, and "
    "may still see their messages as delivered."
)
READ_RECEIPTS = "Read receipts"
SEND_READ_RECEIPTS = "Send read receipts"
READ_RECEIPTS_HINT = "Let supported contacts know when you have read their messages."
BLOCKED_USERS = "Blocked users"
BLOCKED_USERS_HINT = (
    "Everything from these addresses is discarded. You can block somebody in a conversation."
)
NOBODY_BLOCKED = "Nobody is blocked"
UNKNOWN_SENDER = "Not in your contacts"
UNBLOCK = "Unblock"
AUTO_ANNOUNCE_IS_ON = "Hermit announces your address automatically in this network."
AUTO_ANNOUNCE_IS_OFF = "Hermit announces your address in this network only when you ask for it."
OPEN_NETWORK_SETTINGS = "Open network settings"

# Private networks
CREATE_PRIVATE_NETWORK = "Create Private Network"
JOIN_PRIVATE_NETWORK = "Join Private Network"
PRIVATE_IDENTITY_NOTE = (
    "Hermit creates a separate identity with a new address for this network. It is not linked to "
    "your other profiles."
)
NETWORK_NAME = "Network display name"
NETWORK_NAME_HINT = "For example: Friends"
NETWORK_ID = "Network identifier"
NETWORK_ID_HINT = "All members need exactly this identifier. It is not a secret."
NEW_NETWORK_ID = "Generate another identifier"
NETWORK_PASSWORD = "Network password"
CONFIRM_PASSWORD = "Confirm password"
GENERATE_PASSWORD = "Generate password"
PASSWORD_HINT = "At least 12 characters. A generated password is much harder to guess."
PASSWORDS_DIFFER = "The two passwords are not the same."
CONNECTION_TYPE = "Connection type"
LAN_NETWORK = "Private Local Network"
LAN_NETWORK_HINT = "For members on the same Wi-Fi or Ethernet network."
HOST_NETWORK = "Host Private TCP Network"
HOST_NETWORK_HINT = "The others connect to this computer. It has to be on while they write."
JOIN_TCP_NETWORK = "Private TCP Network"
JOIN_TCP_NETWORK_HINT = "Connect to the computer that hosts the network."
LISTEN_ADDRESS = "Listen address"
LISTEN_PORT = "Port"
ENABLE_HOSTING = "Enable hosting"
ENABLE_HOSTING_HINT = "Hermit only accepts connections while this is switched on."
LOOPBACK_ADAPTER = "Only this computer"
ALL_ADAPTERS = "All adapters (not recommended)"
HOSTING_REACH = (
    "Others must be able to reach this address. Hermit does not change your firewall or router. "
    "Behind a home router or a provider with shared addresses (CGNAT), use a VPN that connects "
    "all members, and choose its address here."
)
YOUR_NAME_HERE = "Your name in this network"
CREATE_NETWORK_CONFIRM = "Create network"
SAVE_NETWORK = "Save network profile"
CONNECT = "Connect"
JOIN_NOTE = (
    "Ask the owner of the network for these values. Hermit can only check the password after "
    "another member has been reached."
)

NETWORK_CREATED = "“{name}” is ready"
NETWORK_CREATED_TEXT = (
    "Give these details to everybody who should join. Send the password in another way than the "
    "rest, and not through a public chat. Whoever has it can join and can pass it on."
)
COPY_DETAILS = "Copy connection details"
ADDRESS_OF_HOST = "(the address of the computer that hosts the network)"
COPY_PASSWORD = "Copy password"
COPIED_SHORT = "Copied"
LATER = "Later"

NETWORK_NAME_ROW = "Network"
ROLE = "Role"
ROLES = {
    ConnectionType.LAN: "Member on the local network",
    ConnectionType.TCP_HOST: "Host: other members connect to this computer",
    ConnectionType.TCP_CLIENT: "Client: connected to the host of the network",
}
CHANGE_PASSWORD = "Change password"
CHANGE_PASSWORD_TITLE = "Change Network Password"
CHANGE_PASSWORD_TEXT = (
    "Every other member has to enter the new password too. Until then they cannot exchange "
    "messages with you in this network. This is the only way to remove somebody who knows the "
    "old one. Hermit does not send the password to anybody."
)
ENTER_PASSWORD = "Enter password"
ENTER_PASSWORD_TITLE = "Enter Network Password"
ENTER_PASSWORD_TEXT = "Use this if the owner of the network has given you another password."
REJOIN_TEXT = "You have left this network. Enter its password to use it again."
PASSWORD_SAVED = "The password was saved."
LEAVE_NETWORK = "Leave Network"
LEAVE_TITLE = "Leave “{name}”?"
LEAVE_TEXT = (
    "Hermit disconnects from this network and forgets its password. Your identity, contacts and "
    "messages of this network stay on this device. Other members are not told."
)
LEAVE_ACTIVE_TEXT = " Hermit then restarts and stays disconnected until you open another network."
LEAVE_DELETE = "Also delete identity, contacts and messages of this network permanently"
OPEN_PROFILE = "Open"
RENAME_PROFILE = "Rename"
DELETE_PROFILE = "Delete"
DELETE_PROFILE_TITLE = "Delete “{name}”?"
DELETE_PROFILE_TEXT = (
    "The identity, the contacts and all messages of this network are permanently deleted from "
    "this device. Nobody can restore them, and you can never use this address again."
)
DELETE_ACTIVE_PROFILE_TEXT = " Hermit then restarts and opens “{name}”."
CURRENTLY_OPEN = "open now"
HAS_LEFT = "left"
CLOSE = "Close"
NODES_NEARBY = "Local nodes"
MEMBERS_CONNECTED = "Verified members connected"
CONNECTIONS = "Open connections"
REJECTED = "Connections with wrong access data"
PROFILE_DIRECTORY = "Profile directory"

LAN_ENABLE = "Enable local network discovery"
LAN_HINT = "Finds other Reticulum nodes on the same Wi-Fi or Ethernet network."
TCP_ENABLE = "Enable TCP connection"
TCP_HINT = "Connects to a Reticulum endpoint that you trust, for example over the Internet."
TCP_HOST = "Hostname or IP address"
TCP_PORT = "Port"
CUSTOM_ADDRESS = "+ Custom address"
PUBLIC_NODES_NOTE = (
    "Public nodes are operated by third parties and may observe your IP address and connection "
    "metadata."
)
TEST_CONNECTION = "Test connection"
TESTING_CONNECTION = "Testing connection..."
ENDPOINT_RESULTS = {
    EndpointResult.REACHABLE: "TCP endpoint reachable",
    EndpointResult.TIMED_OUT: "Connection timed out",
    EndpointResult.REFUSED: "Connection refused",
    EndpointResult.UNRESOLVED: "Hostname could not be resolved",
    EndpointResult.FAILED: "Connection failed",
}
ENDPOINT_REACHABLE_NOTE = "This does not prove that a Reticulum node is running there."
APPLY = "Apply settings"
RESTART_NOTICE = "Restart Hermit to use the changed network settings."
ANNOUNCEMENTS = "Announcements"
AUTO_ANNOUNCE = "Automatic announcements"
AUTO_ANNOUNCE_HINT = (
    "Automatically publish your messaging address to the active network. Disabling this option "
    "stops Hermit's automatic announcements. Previously shared addresses may remain known to "
    "other users."
)
ANNOUNCE_ONCE_HINT = (
    "The public network forgets the way to you when Hermit is closed. Without automatic "
    "announcements, announce your address after every start if others should be able to write "
    "first. An announcement also contains your display name."
)
ANNOUNCE_NOW = "Announce now"
ANNOUNCEMENT_SENT = "Announcement sent"
LAST_ANNOUNCEMENT = "Last announcement: {time}"
NEVER = "Never"
NOT_ANNOUNCED_TEXT = (
    "Others may not be able to write to you, because your address was not announced since the "
    "start."
)
DO_NOT_SHOW_AGAIN = "Don't show again"
ANNOUNCE_NOTICE_TITLE = "Automatic announcements"
ANNOUNCE_NOTICE_TEXT = (
    "You can now decide whether Hermit announces your address by itself. For this existing "
    "profile it stays switched on, as before, so that your contacts can still reach you. New "
    "network profiles start with it switched off. You can change this at any time in the network "
    "settings."
)
KEEP_ON = "Keep on"
TURN_OFF = "Turn off"
CONNECTION_STATUS = "Connection status"
LAST_ERROR = "Last connection error"
NONE = "None"
GRAIN = "Film grain texture"
GRAIN_HINT = "A static, fine texture on the background."
STARTUP_ANIMATION = "Show startup Hermit animation"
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
QUIT = "Quit"
OPEN_PUBLIC_PROFILE = "Open Public Reticulum"
OPEN_PUBLIC_QUESTION = (
    "You can open the profile “Public Reticulum” instead. It uses the public network with your "
    "public identity."
)
UNEXPECTED_ERROR = "Something unexpected went wrong. Details are in the log file."

_HEADLINES = {
    NetworkState.INITIALIZING: "Starting network",
    NetworkState.LOCAL_ACTIVE: "Local network active",
    NetworkState.TCP_CONNECTING: "TCP connecting",
    NetworkState.TCP_CONNECTED: "TCP connected",
    NetworkState.TCP_DISCONNECTED: "TCP disconnected",
    NetworkState.HOSTING: "Hosting, nobody connected yet",
    NetworkState.PRIVATE_VERIFIED: "Private network connected",
    NetworkState.PRIVATE_NOT_VERIFIED: "Private network not verified",
    NetworkState.UNAVAILABLE: "Network unavailable",
    NetworkState.ERROR: "Network error",
}
PREPARING_ADDRESS = "Preparing your address. This happens once."


def network_headline(status: NetworkStatus) -> str:
    headline = status.headline
    if status.mode is NetworkMode.PRIVATE and headline is NetworkState.TCP_CONNECTED:
        return "TCP connected, checking network"
    if headline is NetworkState.PRIVATE_NOT_VERIFIED and status.tcp.state is TcpState.CONNECTED:
        return "TCP connected — private network not verified"
    if headline is NetworkState.HOSTING and status.host.clients:
        return "Hosting, no verified member"
    return _HEADLINES[headline]


def network_detail(status: NetworkStatus) -> str:
    """One line that explains what the headline is based on."""
    headline = status.headline
    if headline is NetworkState.INITIALIZING:
        return "Contacts and history are available"
    if status.error:
        return status.error
    if status.has_interface and not status.address_ready:
        return PREPARING_ADDRESS
    if status.mode is NetworkMode.PRIVATE:
        return _private_detail(status)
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


def _private_detail(status: NetworkStatus) -> str:
    """Never says more about the password than what another member has proven."""
    host, tcp, lan = status.host, status.tcp, status.lan
    if host.enabled:
        if not host.listening:
            return host.problem or "Starting to listen"
        if host.members:
            return f"{members(host.members)} connected"
        if host.rejected:
            return "Somebody connected with a wrong identifier or password"
        return f"Listening on {host.endpoint}"
    if status.membership is Membership.NOT_VERIFIED:
        return "No answer. The identifier or the password may be wrong"
    if tcp.state is TcpState.CONNECTED:
        return tcp.endpoint or ""
    if tcp.state is not TcpState.DISABLED:
        return tcp.last_error or tcp.endpoint or ""
    if lan.active:
        return lan_peers(lan.peers)
    if lan.enabled:
        return lan.problem or "Starting local network"
    return "Hosting is switched off"


def members(count: int) -> str:
    return "1 member" if count == 1 else f"{count} members"


def profile_detail(profile: NetworkProfile, *, is_open: bool) -> str:
    """The second line of a network profile in a list."""
    parts = [MODES[profile.mode]]
    if profile.connection is ConnectionType.LAN:
        parts.append("local network")
    elif profile.endpoint:
        is_host = profile.connection is ConnectionType.TCP_HOST
        parts.append(f"{'host' if is_host else 'client of'} {profile.endpoint}")
    if profile.state is ProfileState.LEFT:
        parts.append(HAS_LEFT)
    if is_open:
        parts.append(CURRENTLY_OPEN)
    return " · ".join(parts)


def connection_details(profile: NetworkProfile) -> str:
    """What other people need to join, except for the password."""
    lines = [
        f"Private network for Hermit: {profile.display_name}",
        f"Network identifier: {profile.network_id}",
    ]
    if profile.endpoint:
        is_specific = profile.host not in ("0.0.0.0", "::")
        lines += [
            f"Connection type: {JOIN_TCP_NETWORK}",
            f"Hostname or IP address: {profile.host if is_specific else ADDRESS_OF_HOST}",
            f"Port: {profile.port}",
        ]
    else:
        lines.append(f"Connection type: {LAN_NETWORK}")
    return "\n".join([*lines, "Password: sent separately"])


def selected_text(count: int, limit: int) -> str:
    if count > limit:
        return f"{count} selected. Only {limit} can be invited."
    return f"{count} of up to {limit} selected"


def progress_text(progress: GroupProgress) -> str:
    text = f"Delivered {progress.delivered}/{progress.total}"
    return f"{text} · Read {progress.read}/{progress.total}" if progress.read else text


def group_summary(group: Group, names: dict[str, str], *, is_owner: bool) -> str:
    """The line below the name of a group."""
    owner = names[group.owner_address]
    match group.state:
        case GroupState.INVITED:
            return "Invitation"
        case GroupState.JOINING:
            return f"Waiting for {owner}"
        case GroupState.LEFT:
            return "You have left this group"
        case GroupState.REMOVED:
            return "You are no longer a member"
        case GroupState.CLOSED:
            return "Closed"
    role = "You are the owner" if is_owner else f"Owner: {owner}"
    return f"{members(group.member_count)} · {role}"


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
