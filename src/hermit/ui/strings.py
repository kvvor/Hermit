"""All texts of the interface in one place, as preparation for translations."""

from collections.abc import Sequence

from hermit.config.settings import MessagePolicy
from hermit.core.endpoint_check import EndpointResult
from hermit.models.access import (
    REFUSALS,
    Admission,
    HostedInvitation,
    Invitation,
    JoinState,
)
from hermit.models.access import MemberState as AccessState
from hermit.models.contact import ContactState
from hermit.models.discovery import Freshness, PeerFilter, PeerOrder, Retention
from hermit.models.group import Group, GroupState, MemberState
from hermit.models.message import DeliveryStatus, GroupProgress
from hermit.models.network import Membership, NetworkState, NetworkStatus, TcpState
from hermit.models.network_profile import (
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    ProfileState,
    Transport,
    is_onion_name,
)
from hermit.models.tor import OnionState, OnionStatus, TorState, TorStatus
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
NAME_IS_PUBLIC = "Others only see the name if you share it, for example in a group."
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

MESSAGES = "Messages"
DISCOVERY = "Discovery"
NAVIGATION = "Sections"
NO_ACCEPTED_CONTACTS = "No contacts yet"

# Discovery
SEARCH_PEERS = "Search by name or address"
PEER_LIST = "Discovered users"
PEER_FILTERS = {
    PeerFilter.ALL: "All",
    PeerFilter.RECENT: "Recent",
    PeerFilter.CONTACTS: "Contacts",
    PeerFilter.UNKNOWN: "Unknown",
    PeerFilter.BLOCKED: "Blocked",
}
PEER_FILTER_HINTS = {
    PeerFilter.ALL: "Everybody whose announcement was received",
    PeerFilter.RECENT: "Announced within the last 30 minutes",
    PeerFilter.CONTACTS: "Addresses that are in your contacts",
    PeerFilter.UNKNOWN: "Addresses that are not in your contacts",
    PeerFilter.BLOCKED: "Addresses that you have blocked",
}
SORT_BY = "Sort by"
PEER_ORDERS = {
    PeerOrder.LAST_ANNOUNCED: "Last announced",
    PeerOrder.FIRST_SEEN: "First discovered",
    PeerOrder.NAME: "Name",
    PeerOrder.HOPS: "Hops",
    PeerOrder.COUNT: "Announcements",
}
UNNAMED_PEER = "Unnamed user"
CONTACT_TAG = "Contact"
BLOCKED_TAG = "Blocked"
NOBODY_DISCOVERED = "Nobody discovered yet"
NOBODY_DISCOVERED_TEXT = (
    "Users appear here when they announce their address in this network. That can take a while. "
    "You do not have to announce yourself to see them."
)
NOBODY_MATCHES = "Nobody matches this search or filter"
DISCOVERY_IS_OFF = "Discovery is switched off"
DISCOVERY_IS_OFF_TEXT = "Hermit does not remember who announces an address. Messages work as usual."
OPEN_PRIVACY_SETTINGS = "Open privacy settings"
SEND_MESSAGE = "Send message"
MORE_ACTIONS = "More actions"
SHOW_DETAILS = "Show details"
CLOSE_DETAILS = "Close details"
REMOVE_FROM_DISCOVERY = "Remove from discovery"
REMOVED_MAY_RETURN = (
    "Only removes the entry from this list. It appears again if another announcement is received."
)
FIRST_DISCOVERED = "First discovered"
LAST_ANNOUNCED = "Last announced"
ROUTE_DISTANCE = "Route distance"
RECEIVED_THROUGH = "Received through"
ANNOUNCEMENT_COUNT = "Announcements"
ANNOUNCED_NAME = "Announced name"
CONTACT_STATUS = "Contact status"
CONTACT_STATES = {
    None: "Not a contact",
    ContactState.ACCEPTED: "In your contacts",
    ContactState.REQUEST: "Message request",
}
VERIFICATION = "Verification"
NOT_VERIFIED = "Not verified"
UNKNOWN = "Unknown"
PEER_NOTE = (
    "The name was chosen by this user and proves nothing. An announcement does not tell whether "
    "somebody is online."
)
FRESHNESS = {
    Freshness.NEW: "Announced within the last 5 minutes",
    Freshness.RECENT: "Announced within the last 30 minutes",
    Freshness.OLD: "Announced more than 30 minutes ago",
}
AUTO_ANNOUNCE_STATE = "Automatic announcements: {state}"
ON, OFF = "On", "Off"
ANNOUNCE_MYSELF = "Announce myself"

# Chat
NEW_CONVERSATION_NOTE = (
    "This user is not in your contacts. Your first message adds the address to them, so that you "
    "can receive the answer. Nobody has verified who uses this address."
)
EMPTY_STATE = "Select a conversation, add a contact or create a group."
TYPE_MESSAGE = "Type a message…"
SEND = "Send message (Enter)"
RETRY = "Retry"
NEW_MESSAGES = "New messages"
LATEST_MESSAGES = "Latest messages"
LOAD_EARLIER = "Show earlier messages"
LOAD_LATER = "Show later messages"

# Replies
REPLY = "Reply"
REPLYING_TO = "Replying to {name}"
REPLYING_TO_YOURSELF = "Replying to yourself"
CANCEL_REPLY = "Cancel the reply (Esc)"
RETURN_TO_REPLY = "Return to reply"
QUOTE_OF_YOU = "You"
NO_TEXT = "Message without text"
GO_TO_ORIGINAL = "Go to the original message"
QUOTED_BY = "Quoted by {name}"
QUOTE_NOT_VERIFIED = (
    "The original message is not on this device. The author of the reply has sent this text, and "
    "nobody can check it."
)
ORIGINAL_UNAVAILABLE = "Original message unavailable"
ORIGINAL_UNAVAILABLE_NOTE = (
    "It was deleted on this device, never arrived, or was written before you joined."
)
CANNOT_REPLY = "Nobody else has this message, so it cannot be answered."
COPY_TEXT = "Copy text"
COPY_SELECTION = "Copy selected text"
SELECT_ALL = "Select all"
COPY_MESSAGE_ID = "Copy message ID"
MESSAGE_DETAILS = "Message details"
DELETE_MESSAGE = "Delete…"
DELETE_MESSAGE_TITLE = "Delete this message?"
DELETE_MESSAGE_TEXT = (
    "It is permanently deleted from this device. Nobody else is told, and others keep their copies."
)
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
WRITTEN_BY = "From: {name}"
WRITTEN_AT = "Written: {time}"
RECEIVED_AT = "Received: {time}"
STATUS_OF_MESSAGE = "Status: {status}"
REPLY_TO_MESSAGE = "Reply to: {text}"
MESSAGE_ID = "Message ID"
RECIPIENTS = "Recipients"
RETRY_FAILED = "Retry"
MISSING_RECEIPT_NOTE = (
    "A missing read receipt does not mean that a message was not read. Every member decides "
    "whether receipts are sent."
)
GROUP_PROGRESS_TOOLTIP = "Confirmed deliveries and read receipts of all recipients. {hint}"
GROUP_PROGRESS_HINT = "Select Info to see every recipient."

# Connection details
CONNECTION_DETAILS = "Connection details"
NETWORK_SETTINGS = "Network settings"
RETRY_CONNECTION = "Retry connection"
FACT_PROFILE = "Network profile"
FACT_MODE = "Network mode"
FACT_TRANSPORT = "Transport"
FACT_TOR = "Tor"
FACT_ONION = "Onion service"
FACT_ENDPOINT = "Endpoint"
FACT_RETICULUM = "Reticulum"
FACT_MEMBERS = "Members connected"
FACT_DISCOVERY = "Local discovery"
FACT_DIRECT = "Direct TCP"
FACT_KILL_SWITCH = "Kill Switch"
FACT_ANNOUNCEMENTS = "Announcements"
FACT_RECEIPTS = "Read receipts"
ENABLED, DISABLED, BLOCKED = "Enabled", "Disabled", "Blocked"
ACTIVE, AUTOMATIC, MANUAL_ONLY = "Active", "Automatic", "Only manually"
TRANSPORTS = {Transport.DIRECT: "Direct TCP", Transport.TOR: "Tor"}
TRANSPORT_LOCAL = "Local network"
TRANSPORT_HOST = "Direct TCP, hosted here"
TRANSPORT_ONION = "Tor Onion Service"
TOR_STATES = {
    TorState.DISABLED: "Not used",
    TorState.STARTING: "Starting",
    TorState.BOOTSTRAPPING: "Loading network information",
    TorState.CONNECTING: "Building the first circuit",
    TorState.CONNECTED: "Connected",
    TorState.RECONNECTING: "Restarting",
    TorState.DISCONNECTED: "Disconnected",
    TorState.BLOCKED: "No progress",
    TorState.ERROR: "Cannot start",
    TorState.STOPPING: "Stopping",
}
ONION_STATES = {
    OnionState.DISABLED: "Hosting disabled",
    OnionState.WAITING_FOR_TOR: "Waiting for Tor",
    OnionState.STARTING_SERVER: "Starting local server",
    OnionState.CREATING: "Creating onion service",
    OnionState.PUBLISHING: "Publishing onion service",
    OnionState.PUBLISHED: "Service published",
    OnionState.INTERRUPTED: "Hosting interrupted",
    OnionState.FAILED: "Hosting failed",
}
NOTE_DIRECT = "Your network endpoint can observe your connecting IP address."
NOTE_HOST = "Everybody who connects to this computer can see its IP address."
NOTE_LOCAL = "Computers on your local network can see that Hermit is used here."
NOTE_TOR = (
    "The endpoint sees a connection from the Tor network instead of your IP address. Your "
    "Internet provider can see that you use Tor. This does not hide who you are from the people "
    "you write to."
)

# Messages about the connection
BLOCKED_TITLE = "Connection blocked"
BLOCKED_TEXT = (
    "Tor is currently unavailable. Hermit has paused network activity to protect your privacy. "
    "Your messages remain queued."
)
JOINING_TITLE = "Joining “{name}”"
JOINING_TEXT = "Hermit is asking the host to let you in. The host has to be online for that."
WAITING_TITLE = "Waiting for the host"
WAITING_TEXT = (
    "Your request has arrived. The host decides whether you can join, and Hermit asks again from "
    "time to time while it is open."
)
JOINED = "The host has let you in. Welcome to “{name}”."
REFUSED_TITLE = "You cannot use this network"
USE_ANOTHER_INVITATION = "Use another invitation"
REVIEW_REQUESTS = "Review"

# Updates
UPDATE_AVAILABLE = "Update available"
UPDATE_DOWNLOADING = "Downloading update"
UPDATE_VERIFYING = "Verifying update"
UPDATE_READY = "Ready to install"
UPDATE_PREPARING = "Preparing the update"
UPDATE_CLOSING = "Hermit closes and starts again"
UPDATE_FAILED = "Update not installed"
UPDATE_RUNNING_TITLE = "Hermit is being updated"
UPDATE_UNDONE = "Hermit {version} was not installed"
UPDATE_INSTALLED = "Hermit was updated to version {version}."
UPDATE_INTRO = "A new version of Hermit is available."
VERSION = "Version {version}"
CURRENT_VERSION = "Current version"
NEW_VERSION = "New version"
DOWNLOAD_SIZE = "Download size"
CHANNEL = "Channel"
PUBLISHED_ON = "Published"
WHATS_NEW = "What's new"
NO_NOTES = "The developer has not described this version."
FULL_NOTES = "View full release notes"
RELEASE_HISTORY = "Release history"
VIEW_HISTORY = "View release history"
NO_HISTORY = "Hermit has not received a list of versions yet. Check for updates first."
EMPTY_HISTORY = "The signed list was received and verified. It does not contain any version yet."
HISTORY_HINT = "All versions that the developer has signed, and what is new in them."
UPDATE_NOW = "Update now"
REMIND_LATER = "Remind me later"
SKIP_VERSION = "Skip this version"
CANCEL_DOWNLOAD = "Cancel download"
RESTART_AND_UPDATE = "Restart and update"
TRY_AGAIN = "Try again"
DOWNLOAD_SPEED = "Download speed"
REMAINING_TIME = "Remaining time"
UPDATE_CHECKS = {
    UpdateCheck.DOWNLOADED: "Download completed",
    UpdateCheck.SIZE: "File size verified",
    UpdateCheck.SIGNATURE: "Digital signature verified",
    UpdateCheck.INTEGRITY: "Integrity verified",
    UpdateCheck.PLATFORM: "Platform compatibility verified",
}
INSTALL_HINT = (
    "Hermit closes, installs the new version and starts again. Your identity, contacts, messages "
    "and networks stay as they are. If the new version does not start, Hermit goes back to this "
    "one."
)


def interrupted_by_update(count: int) -> str:
    """Nothing is sent again without the user, also not after an update."""
    if count == 1:
        return (
            "One message has not been delivered yet. If Hermit closes before that, you have to "
            "send it again."
        )
    return (
        f"{count} messages have not been delivered yet. If Hermit closes before that, you have to "
        "send them again."
    )


PREPARING_HINT = (
    "The new version is checked again and unpacked. Hermit closes by itself as soon as that is "
    "done."
)
INSTALL_FROM_SOURCE = "This copy of Hermit runs from its source code. Update it with Git."
WAITS_FOR_TOR = "Waiting for Tor. Hermit does not use a direct connection instead."
UPDATE_VIA_TOR = "The update is downloaded through Tor."
UPDATE_VIA_DIRECT = "The update comes from GitHub, which sees the IP address of this computer."
UNTRUSTED_UPDATE = "Do not install this file from another place either."
DATA_SET_ASIDE = (
    "The new version had already converted your database, so Hermit continues with the copy that "
    "was made before. The converted file was kept:"
)

UPDATE_NOTICE = {
    Transport.DIRECT: (
        "Hermit looks for new versions on GitHub from time to time. GitHub then sees the IP "
        "address of this computer, but nothing about you or your messages."
    ),
    Transport.TOR: (
        "Hermit looks for new versions on GitHub from time to time. That goes through Tor, so "
        "GitHub does not see your IP address."
    ),
}
OK = "OK"
UPDATE_SETTINGS = "Settings"

CHECK_FOR_UPDATES = "Check for updates"
SHOW_UPDATE = "Show update"
UPDATE_PREFERENCES = "Update preferences"
AUTOMATIC_CHECKS = "Automatically check for updates"
AUTOMATIC_DOWNLOAD = "Automatically download updates"
AUTOMATIC_DOWNLOAD_HINT = "Hermit never installs an update without your confirmation."
NOTIFY_UPDATES = "Notify when a new version is available"
UPDATE_CHANNEL = "Update channel"
CHANNELS = {Channel.STABLE: "Stable", Channel.BETA: "Beta", Channel.ALPHA: "Alpha"}
CHANNEL_HINTS = {
    Channel.STABLE: "Receive officially released versions.",
    Channel.BETA: "Receive stable releases, release candidates and beta versions.",
    Channel.ALPHA: "Receive all available development releases.",
}
NO_DOWNGRADE = "Another channel never replaces your version with an older one."
CHECK_FREQUENCY = "Check frequency"
CHECK_INTERVALS = {
    CheckInterval.START: "On application startup",
    CheckInterval.HOURS_6: "Every 6 hours",
    CheckInterval.HOURS_12: "Every 12 hours",
    CheckInterval.DAY: "Every 24 hours",
    CheckInterval.WEEK: "Every 7 days",
    CheckInterval.MANUAL: "Manual only",
}
NETWORK_PRIVACY = "Network privacy"
UPDATE_CONNECTION = "Update connection"
FOLLOWS_POLICY = "Follows the active network"
CURRENT_TRANSPORT = "Current transport"
UPDATE_PRIVACY = {
    Transport.DIRECT: (
        "GitHub and its delivery servers see the IP address of this computer when Hermit looks "
        "for a new version or downloads it. They do not learn your name, address, contacts, "
        "networks or messages."
    ),
    Transport.TOR: (
        "GitHub sees the address of a Tor exit and not the one of this computer. If Tor is not "
        "available, Hermit waits. It never looks for updates over a direct connection instead."
    ),
}
ALLOW_UPDATES = "Allow connections to GitHub from this private network"
ALLOW_UPDATES_HINT = (
    "A private network normally only connects to its own host. With this permission, Hermit also "
    "connects to GitHub to look for new versions."
)
OBSTACLES = {
    Obstacle.NOT_SET_UP: (
        "This build cannot update itself. It does not contain the key of the developer, so Hermit "
        "could not verify a new version."
    ),
    Obstacle.LOCAL_ONLY: (
        "This network never connects to the Internet, so Hermit does not look for updates here. "
        "Open another network to do that."
    ),
    Obstacle.NEEDS_CONSENT: (
        "Hermit does not connect to GitHub from a private network, unless you allow it below."
    ),
}
LAST_CHECK = "Last successful check"
NEVER_CHECKED = "Hermit has not looked for updates yet."
UP_TO_DATE = "Your version is the newest one in the channel “{channel}”."
CHECKING_FOR_UPDATES = "Looking for updates…"
CHECK_FAILED = "Hermit could not look for updates."


def pending_text(count: int) -> str:
    if count == 1:
        return "Somebody asks to join your network."
    return f"{count} people ask to join your network."


# Settings
SECTION_PROFILE = "Profile"
SECTION_NETWORK = "Network"
SECTION_PRIVACY = "Privacy"
SECTION_APPEARANCE = "Appearance"
SECTION_UPDATES = "Updates"
SECTION_ABOUT = "About"
DISPLAY_NAME = "Display name"
DISPLAY_NAME_HINT = (
    "Visible to members of your groups and to hosts whose invitation you use. The network "
    "settings decide whether it is part of your announcements."
)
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
CONNECTION_TRANSPORT = "Connection transport"
TRANSPORT_HINTS = {
    Transport.DIRECT: "Connect directly to a Reticulum endpoint.",
    Transport.TOR: "Route the connection of this network through Tor.",
}
NO_TOR_ON_LAN = (
    "This network uses the local network interfaces. Tor only reaches addresses on the Internet, "
    "so it cannot be used here."
)
NO_TOR_FOR_HOST = (
    "The others connect to this computer directly. To be found through Tor without showing your "
    "IP address, create a private onion network instead."
)
ONION_NEEDS_TOR = "An onion address can only be reached through Tor."
LAN_NOT_WITH_TOR = (
    "Switched off while Tor is used. Local discovery cannot use Tor, and it would show other "
    "computers on this network that you use Hermit."
)
TOR_NODE_HINT = (
    "Hermit reaches this node through Tor, and Tor looks up its name. Some nodes do not accept "
    "connections from Tor. An onion address works too."
)
CONNECTING_TO_TOR_NETWORK = "Connecting to the Tor network"
KILL_SWITCH = "Tor Kill Switch"
KILL_SWITCH_ACTIVE = "ACTIVE"
AFTER_RESTART = "AFTER THE RESTART"
KILL_SWITCH_TEXT = (
    "Prevents Hermit from switching to a direct connection if Tor becomes unavailable. It "
    "protects this program, not other programs on this computer."
)
KILL_SWITCH_FACTS = (
    ("Direct TCP", "Blocked"),
    ("Local discovery", "Blocked"),
    ("Destination DNS", "Through Tor"),
    ("Automatic fallback", "Disabled"),
)
LEAVE_TOR_TITLE = "Connect without Tor?"
LEAVE_TOR_TEXT = (
    "After the restart Hermit connects directly. The endpoint then sees your IP address, your "
    "Internet provider sees the endpoint, and the kill switch is off. Messages that wait in this "
    "network are sent over the direct connection."
)
LEAVE_TOR = "Use direct connections"
STATUS = "Status"
HOSTING = "Hosting"
VIRTUAL_PORT = "Virtual port"
CONNECTED_CLIENTS = "Connected members"
ONION_ADDRESS = "Onion address"
ADDRESS_NOT_CREATED = "Created by Tor when hosting starts for the first time"
ONION_NOTE = (
    "The address stays the same after a restart. This computer must be on, and connected to Tor, "
    "while members use the network."
)
STOP_HOSTING = "Stop hosting"
START_HOSTING = "Start hosting"
NEW_ONION_ADDRESS = "New address"
NEW_ONION_TITLE = "Replace the onion address?"
NEW_ONION_TEXT = (
    "Hermit gives up the present address for ever and creates another one. All invitations and "
    "saved connections with the old address stop working, so every member needs a new invitation. "
    "The members and the messages stay."
)
NEW_ONION_CONFIRM = "Replace the address"
CREATE_INVITATION = "Create invitation"
MANAGE_ACCESS = "Invitations and members"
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
DISCOVERY_SHOW = "Show discovered users"
DISCOVERY_SHOW_HINT = (
    "List users who announce their address in this network. Reticulum receives these "
    "announcements anyway, because it needs them to find routes."
)
DISCOVERY_SAVE = "Save discovery history"
DISCOVERY_SAVE_HINT = (
    "Without it, the list only exists until Hermit is closed. Switching it off also deletes what "
    "was saved before."
)
DISCOVERY_HIDE_BLOCKED = "Hide blocked users"
DISCOVERY_KEEP = "Keep discovery history for"
SESSION_ONLY = "Current session only"
RETENTIONS = {
    Retention.HOUR: "1 hour",
    Retention.DAY: "24 hours",
    Retention.WEEK: "7 days",
    Retention.MONTH: "30 days",
    Retention.FOREVER: "Until manually cleared",
}
DISCOVERY_LIMIT = "Maximum stored peers"
CLEAR_DISCOVERY = "Clear discovery history"
CLEAR_DISCOVERY_TITLE = "Clear the discovery history?"
CLEAR_DISCOVERY_TEXT = (
    "All discovered users of this network are removed from the list and from this device. "
    "Contacts and messages stay. Users appear again when they announce themselves."
)
CLEAR = "Clear"
CLEARED = "Cleared."
DISCOVERY_INDEPENDENT = (
    "These settings only change what you see and what is stored. They do not announce you, and "
    "they do not hide you."
)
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
ONION_NETWORK = "Host Private Onion Network"
ONION_NETWORK_HINT = (
    "Host a private network through Tor. Works behind every router, and the members do not see "
    "your IP address. This computer has to be on, and Tor has to work, while they write."
)
ONION_CREATE_NOTE = (
    "Tor creates the onion address when the network is opened for the first time. No other "
    "address of this computer is used, and no port has to be opened."
)
WHO_CAN_JOIN = "Who can join"
ONLY_INVITED = "Only people whom I let in"
ONLY_INVITED_HINT = (
    "Everybody needs an invitation. You can limit it, revoke it, and remove single members later."
)
WITH_PASSWORD = "Everybody who knows the password"
WITH_PASSWORD_HINT = (
    "Simple, but single persons cannot be removed. You would have to change the password for all."
)
PASSWORD_IS_AUTOMATIC = (
    "Hermit creates the password of the network and gives it to members after you have let them in."
)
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
THROUGH_TOR = "Connect through Tor"
THROUGH_TOR_HINT = "Always used for an onion address."
JOIN_NOTE = (
    "Ask the owner of the network for these values. Hermit can only check the password after "
    "another member has been reached."
)

NETWORK_CREATED = "“{name}” is ready"
NETWORK_CREATED_TEXT = (
    "Give these details to everybody who should join. Send the password in another way than the "
    "rest, and not through a public chat. Whoever has it can join and can pass it on."
)
NETWORK_CREATED_INVITE = (
    "Open the network now. Then create an invitation for everybody who should join."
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
    ConnectionType.ONION_HOST: "Host: other members find this computer through Tor",
}


# Invitations to a network
CREATE_INVITATION_TITLE = "Create Invitation"
EXPIRATION = "Expiration"
MAXIMUM_USES = "Maximum uses"
UNLIMITED = "Unlimited"
REQUIRE_APPROVAL = "Require host approval"
REQUIRE_APPROVAL_HINT = (
    "Hermit asks you before it lets somebody in. Recommended, because a link can be forwarded."
)
GENERATE_INVITATION = "Generate invitation"
REACHABLE_ADDRESS = "Address of this computer for the others"
REACHABLE_ADDRESS_HINT = (
    "The hostname or IP address under which the others reach this computer, for example the "
    "address of your VPN. Everybody with the invitation can read it."
)
REACHABLE_ADDRESS_MISSING = "Enter the address under which the others reach this computer."
SHARED_INVITATION_TEXT = (
    "This network lets in everybody who knows its password. The link contains the password, so it "
    "does not expire and cannot be revoked. To take it back, change the password of the network."
)
INVITATION_TITLE = "Invitation to “{name}”"
INVITATION_LINK = "Invitation link"
COPY_INVITATION = "Copy invitation"
INVITATION_WARNING = (
    "This invitation grants access to your private network. Share it only with people you trust."
)
SHARED_INVITATION_WARNING = (
    "This link contains the password of the network and works until you change the password. "
    "Share it only with people you trust."
)
QR_CODE = "QR code of the invitation"
SAVE_QR_CODE = "Save QR code"
QR_FILE_NAME = "Hermit invitation.png"
PNG_FILES = "PNG picture (*.png)"
PICTURE_FILES = "Pictures (*.png *.jpg *.jpeg *.bmp *.webp)"
QR_NOT_SAVED = "The picture could not be saved there."
QR_FILE_UNREADABLE = "This file is not a picture that Hermit can read."
QR_FILE_TOO_LARGE = "This picture is too large."
NO_QR_IN_IMAGE = "There is no readable QR code in this picture."
NO_QR_ON_SCREEN = (
    "There is no readable QR code on the screen. Open the picture with the code beside this "
    "window, large enough, and try again."
)
QR_IS_NO_INVITATION = "This QR code is not a Hermit invitation."
SEVERAL_QR_CODES = "There are several different invitations. Show only one of them."
REVOKE = "Revoke"
REVOKE_INVITATION = "Revoke invitation"
REVOKE_TITLE = "Revoke this invitation?"
REVOKE_TEXT = (
    "Nobody can use it any more, and open requests with it are declined. People who are already "
    "members stay members. You can remove them separately."
)

# Joining a network
PASTE_LINK_HINT = "hermit://join/..."
PASTE_FROM_CLIPBOARD = "Paste from clipboard"
IMPORT_QR_IMAGE = "Import QR image"
SCAN_QR_CODE = "Scan QR code on the screen"
SCAN_QR_HINT = (
    "Hermit looks once at what your screens show now, and forgets the picture immediately. It "
    "does not use a camera."
)
OR = "OR"
ENTER_MANUALLY = "Enter network details manually"
OWN_INVITATION = "This invitation belongs to a network that you host yourself."
JOIN_TITLE = "Join network?"
JOIN_CONFIRM = "Join network"
HOST_FINGERPRINT = "Host fingerprint"
INVITATION_EXPIRES = "Invitation expires"
FINGERPRINT_NOTE = (
    "The invitation was signed with the identity that has this LXMF address. Ask the host in "
    "another way whether it is the address in the settings of the host."
)
YOUR_DISPLAY_NAME = "Your display name"
HOST_SEES_NAME = "The host sees this name and your new address."
KNOWN_NETWORK = (
    "You already have the profile “{name}” for this network. Hermit uses it again, with the same "
    "identity, contacts and messages."
)
KNOWN_NETWORK_MEMBER = (
    "You are already a member of this network. The profile “{name}” gets the connection details "
    "of this invitation, for example a new address of the host. Your identity, contacts and "
    "messages stay."
)
JOIN_RESTARTS = "Hermit restarts to open the network. Nothing is connected before that."

# Members of a hosted network
ACCESS_TITLE = "Access to “{name}”"
WANT_TO_JOIN = "Want to join"
APPROVE = "Approve"
DENY = "Deny"
NO_MEMBERS = "Nobody has joined yet."
ACTIVE_INVITATIONS = "Active invitations"
NO_ACTIVE_INVITATIONS = "There is no invitation that can still be used."
EXPIRED_INVITATIONS = "Expired invitations"
REVOKED_INVITATIONS = "Revoked invitations"
USED_INVITATIONS = "Used invitations"
FORMER_MEMBERS = "Removed or declined people"
FORMER_STATES = {
    AccessState.REMOVED: "removed",
    AccessState.DENIED: "declined",
}
HISTORY = "History"
COPY = "Copy"
QR = "QR"
REMOVE_ACCESS_TITLE = "Remove {name} from this network?"
REMOVE_ACCESS_TEXT = (
    "Hermit closes the connection and does not let this identity in again, unless you give it "
    "another invitation. Messages that were already received stay there. This does not block the "
    "address in your conversations."
)


def lifetime_text(seconds: float | None) -> str:
    if seconds is None:
        return "Never"
    hours = round(seconds / 3600)
    return _count(hours, "hour") if hours <= 24 else _count(hours // 24, "day")


def expires_in(expires_at: float | None, now: float) -> str:
    if expires_at is None:
        return "Never"
    seconds = expires_at - now
    if seconds <= 0:
        return "Expired"
    if seconds < 3600:
        return "In " + _count(max(1, round(seconds / 60)), "minute")
    if seconds < 48 * 3600:
        return "In " + _count(round(seconds / 3600), "hour")
    return "In " + _count(round(seconds / 86400), "day")


def uses_text(invitation: HostedInvitation) -> str:
    limit = "unlimited" if invitation.max_uses is None else invitation.max_uses
    return f"Uses {invitation.uses}/{limit}"


def invitation_facts(invitation: HostedInvitation, now: float) -> tuple[str, str]:
    expires = expires_in(invitation.expires_at, now)
    until = "Does not expire" if invitation.expires_at is None else f"Expires {expires.lower()}"
    approval = "You approve every request" if invitation.needs_approval else "No approval needed"
    return f"{until} · {uses_text(invitation)}", approval


def invitation_summary(invitation: HostedInvitation, now: float) -> str:
    return " · ".join(invitation_facts(invitation, now))


def invitation_transport(invitation: Invitation) -> str:
    if is_onion_name(invitation.host):
        return TRANSPORT_ONION
    if not invitation.host:
        return LAN_NETWORK
    return TRANSPORTS[invitation.transport]


def hosted_kind(profile: NetworkProfile) -> str:
    return {
        ConnectionType.LAN: LAN_NETWORK,
        ConnectionType.ONION_HOST: TRANSPORT_ONION,
    }.get(profile.connection, JOIN_TCP_NETWORK)


def created_text(when: str) -> str:
    return f"Created {when}"


def asked_text(when: str) -> str:
    return f"Asked {when}. The name was chosen by this person."


def last_connected(when: str | None) -> str:
    return f"Last connected {when}" if when else "Has not connected since the approval"


def role_text(profile: NetworkProfile) -> str:
    if profile.state is ProfileState.JOINING:
        return JOINING_ROLE
    return ROLES[profile.connection] if profile.connection else ""


JOINING_ROLE = "Waiting until the host lets you in"
REJOIN_WITH_INVITATION = "You have left this network. Ask the host for a new invitation to return."
ROTATE_PASSWORD_TEXT = (
    "Hermit creates another password for this network and gives it to every member at the next "
    "connection. All connections are closed for a moment. People whom you have removed do not get "
    "the new password."
)
PASSWORD_CHANGED = "The password was changed. Members get it when they connect."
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
TCP_ENABLE = "Connect to a public node"
TCP_HINT = "Connects to a Reticulum endpoint that you trust, for example over the Internet."
TCP_HOST = "Hostname or IP address"
TCP_PORT = "Port"
CUSTOM_ADDRESS = "+ Custom address"
PUBLIC_NODES_NOTE = (
    "Public nodes are operated by third parties and may observe your IP address and connection "
    "metadata."
)
PUBLIC_NODES_TOR_NOTE = (
    "Public nodes are operated by third parties. Through Tor they do not see your IP address, but "
    "still when you are connected and how much data you exchange."
)
TEST_CONNECTION = "Test connection"
TESTING_CONNECTION = "Testing connection..."
TESTING_THROUGH_TOR = "Testing connection through Tor. This can take a minute."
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
AUTO_ANNOUNCE_HINT = "Automatically publish your messaging address to the active network."
ANNOUNCE_NAME = "Include display name"
ANNOUNCE_NAME_HINT = (
    "Include your display name in LXMF announcements. Everybody in this network can then read "
    "it. Without it, others only see your address."
)
ANNOUNCE_ONCE_HINT = (
    "The public network forgets the way to you when Hermit is closed. Without automatic "
    "announcements, announce your address after every start if others should be able to write "
    "first."
)
ANNOUNCE_PRIVACY = (
    "Announcements share your messaging address with the active network. Disabling automatic "
    "announcements does not remove previously published information, and Reticulum still answers "
    "when somebody who knows your address asks for the route to it."
)
ANNOUNCE_NOW = "Announce now"
ANNOUNCEMENT_SENT = "Announcement sent"
ANNOUNCE_NOBODY = "Nobody is connected who could receive an announcement."
ANNOUNCE_NEEDS_TOR = "You can announce your address when Tor is connected."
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
    NetworkState.TOR_CONNECTING: "Connecting to Tor",
    NetworkState.BLOCKED: "Connection blocked",
    NetworkState.JOINING: "Joining network",
    NetworkState.JOIN_REFUSED: "Access refused",
    NetworkState.LOCAL_ACTIVE: "Local network active",
    NetworkState.TCP_CONNECTING: "Connecting",
    NetworkState.TCP_CONNECTED: "Public TCP connected",
    NetworkState.TCP_DISCONNECTED: "Disconnected",
    NetworkState.HOSTING: "Hosting, nobody connected yet",
    NetworkState.PRIVATE_NOT_VERIFIED: "Private network not verified",
    NetworkState.UNAVAILABLE: "Disconnected",
    NetworkState.ERROR: "Network error",
}
_ONION_HEADLINES = {
    OnionState.WAITING_FOR_TOR: "Waiting for Tor",
    OnionState.STARTING_SERVER: "Starting local server",
    OnionState.CREATING: "Creating onion service",
    OnionState.PUBLISHING: "Publishing onion service",
    OnionState.PUBLISHED: "Private Onion Network",
    OnionState.INTERRUPTED: "Hosting interrupted",
    OnionState.FAILED: "Hosting failed",
}
PREPARING_ADDRESS = "Preparing your address. This happens once."
TOR_CONNECTED = "Tor connected"
RETICULUM_CONNECTING = "Connecting to Reticulum…"


def network_headline(status: NetworkStatus) -> str:
    headline, is_private = status.headline, status.mode is NetworkMode.PRIVATE
    match headline:
        case NetworkState.TOR_CONNECTING if status.tor.state in (
            TorState.DISABLED,
            TorState.STARTING,
        ):
            return "Starting Tor"
        case NetworkState.JOINING if status.joining.state is JoinState.WAITING_FOR_APPROVAL:
            return "Waiting for approval"
        case NetworkState.PRIVATE_VERIFIED:
            return private_kind(status)
        case NetworkState.TCP_CONNECTED if is_private:
            return "Connected, checking network"
        case NetworkState.TCP_CONNECTED | NetworkState.TCP_CONNECTING if status.uses_tor:
            return TOR_CONNECTED
        case NetworkState.PRIVATE_NOT_VERIFIED if status.tcp.state is TcpState.CONNECTED:
            return "Connected — private network not verified"
        case NetworkState.HOSTING if status.onion.state is not OnionState.DISABLED:
            return _ONION_HEADLINES[status.onion.state]
        case NetworkState.HOSTING if status.host.clients:
            return "Hosting, no verified member"
    return _HEADLINES[headline]


def private_kind(status: NetworkStatus) -> str:
    """What kind of private network this is, by the connection that it uses."""
    if status.lan.enabled:
        return LAN_NETWORK
    if status.onion.address or is_onion_name((status.tcp.endpoint or "").rpartition(":")[0]):
        return "Private Onion Network"
    return "Private network over Tor" if status.uses_tor else JOIN_TCP_NETWORK


def network_detail(status: NetworkStatus) -> str:
    """One line that explains what the headline is based on."""
    headline = status.headline
    if headline is NetworkState.INITIALIZING:
        return "Contacts and history are available"
    if status.error:
        return status.error
    match headline:
        case NetworkState.TOR_CONNECTING:
            return tor_progress(status.tor)
        case NetworkState.BLOCKED:
            return status.tor.problem or "Tor is not available"
        case NetworkState.JOIN_REFUSED:
            return refusal_text(status)
        case NetworkState.JOINING:
            return status.joining.problem or "Waiting for the answer of the host"
    if status.has_interface and not status.address_ready:
        return PREPARING_ADDRESS
    if status.mode is NetworkMode.PRIVATE:
        return _private_detail(status)
    if status.uses_tor:
        match headline:
            case NetworkState.TCP_CONNECTED:
                return f"Reticulum connected · {short_endpoint(status.tcp.endpoint)}"
            case NetworkState.TCP_CONNECTING:
                return status.tcp.last_error or RETICULUM_CONNECTING
        return status.tcp.last_error or RETICULUM_CONNECTING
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


def tor_progress(tor: TorStatus) -> str:
    return f"{tor.progress}% · {tor.step}" if tor.step else f"{tor.progress}%"


def onion_text(onion: OnionStatus) -> str:
    """Published means that Tor has confirmed it. Reachable means that a connection was tried."""
    text = ONION_STATES[onion.state]
    if onion.state is OnionState.PUBLISHED:
        text += ", reachable" if onion.is_reachable else ", not checked yet"
    return text


def refusal_text(status: NetworkStatus) -> str:
    refusal = Admission.REMOVED if status.is_removed else status.joining.refusal
    return REFUSALS.get(refusal, REFUSALS[Admission.UNKNOWN])


def short_endpoint(endpoint: str | None) -> str:
    """An onion address is too long for one line, and nobody recognises its middle."""
    host, _, port = (endpoint or "").rpartition(":")
    return f"{short_onion(host)}:{port}" if is_onion_name(host) else endpoint or ""


def short_onion(address: str) -> str:
    return f"{address[:8]}…{address[-11:]}"


def _private_detail(status: NetworkStatus) -> str:
    """Never says more about the password than what another member has proven."""
    host, tcp, lan = status.host, status.tcp, status.lan
    if host.enabled:
        if not host.listening:
            return host.problem or "Starting to listen"
        if host.members:
            return f"{members(host.members)} connected"
        if status.onion.problem:
            return status.onion.problem
        if status.onion.state is OnionState.PUBLISHED:
            return "Service published, nobody connected yet"
        if status.onion.state is not OnionState.DISABLED:
            return "Members cannot connect yet"
        if host.rejected:
            return "Somebody connected with a wrong identifier or password"
        return f"Listening on {host.endpoint}"
    if status.membership is Membership.NOT_VERIFIED:
        return "No answer. The identifier or the password may be wrong"
    if tcp.state is TcpState.CONNECTED:
        return short_endpoint(tcp.endpoint)
    if tcp.state is not TcpState.DISABLED:
        return tcp.last_error or short_endpoint(tcp.endpoint)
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
            f"Connection type: {JOIN_TCP_NETWORK}" + (" through Tor" if profile.is_onion else ""),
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


def announce_again(seconds: int) -> str:
    return f"You can announce again in {_count(seconds, 'second')}."


def peer_count(shown: int, total: int) -> str:
    if shown != total:
        return f"{shown} of {total} peers"
    return "1 peer" if total == 1 else f"{total} peers"


def hops_text(hops: int | None) -> str:
    if hops is None:
        return UNKNOWN
    return "1 hop" if hops == 1 else f"{hops} hops"


def time_ago(seconds: float, day: str) -> str:
    """How long ago something was. ``day`` is used for everything before today."""
    if seconds < 1:
        return "just now"
    if seconds < 60:
        return _count(int(seconds), "second") + " ago"
    if seconds < 3600:
        return _count(int(seconds // 60), "minute") + " ago"
    if day == TODAY or seconds < 12 * 3600:
        return _count(int(seconds // 3600), "hour") + " ago"
    return day.lower() if day == YESTERDAY else day


def _count(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def route_text(identity_known: bool, hops: int | None) -> str:
    """Describe the route to a contact without suggesting that they are online."""
    if hops is not None:
        return "Direct route known" if hops <= 1 else f"Route known, {hops} hops"
    return "Identity known, no route yet" if identity_known else "Not discovered yet"


def quarantine_text(count: int) -> str:
    if count == 1:
        return "1 message is held back until its sender is verified"
    return f"{count} messages are held back until their senders are verified"


def megabytes(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB"


def download_text(progress: Progress) -> str:
    return f"{megabytes(progress.done)} of {megabytes(progress.total)}"


def speed_text(progress: Progress) -> str:
    """Only what was really measured."""
    if progress.speed is None or progress.remaining is None:
        return ""
    if progress.speed >= 100_000:
        speed = f"{progress.speed / 1_000_000:.1f} MB/s"
    else:
        speed = f"{progress.speed / 1000:.0f} KB/s"
    seconds = int(progress.remaining) + 1
    if seconds < 60:
        remaining = _count(seconds, "second")
    elif seconds < 3600:
        remaining = _count(seconds // 60 + 1, "minute")
    else:
        remaining = "more than an hour"
    return f"{speed} · {remaining} left"


def percent(progress: Progress | None) -> int:
    return 100 * progress.done // progress.total if progress is not None and progress.total else 0


def update_headline(status: UpdateStatus) -> str:
    return {
        UpdateState.DOWNLOADING: UPDATE_DOWNLOADING,
        UpdateState.VERIFYING: UPDATE_VERIFYING,
        UpdateState.READY: UPDATE_READY,
        UpdateState.PREPARING: UPDATE_PREPARING,
        UpdateState.WAITING: UPDATE_CLOSING,
        UpdateState.FAILED: UPDATE_FAILED,
    }.get(status.state, UPDATE_AVAILABLE)


def history_hint(releases: Sequence[SignedRelease] | None) -> str:
    """``None`` means that there is no verified list, which is more than an empty one."""
    if releases is None:
        return NO_HISTORY
    return HISTORY_HINT if releases else EMPTY_HISTORY


def update_state_text(status: UpdateStatus, channel: Channel) -> str:
    """The state of the search for updates in one or two sentences."""
    if status.obstacle is not None:
        return OBSTACLES[status.obstacle]
    if status.state is UpdateState.CHECKING:
        return WAITS_FOR_TOR if status.waits_for_tor else CHECKING_FOR_UPDATES
    if status.check_error is not None:
        return f"{CHECK_FAILED} {status.check_error}"
    if status.release is not None:
        return f"{update_headline(status)}: {VERSION.format(version=status.release.version)}"
    if not status.last_success:
        return NEVER_CHECKED
    return UP_TO_DATE.format(channel=CHANNELS[channel])
