# Architecture

```text
 ui/  (PySide6, Qt thread)
  │   calls services            ▲ events, queued by EventBridge
  ▼                             │
 application.py ─────────── core/events.py
  │
 core/  ProfileService · ContactService · MessagingService · GroupService · GroupMessages
        ReceiptService · EventOutbox · Capabilities · OutboundWorker · IdentityStore
        NetworkPolicy · AccessService · invitations · DiscoveryService · UpdateService
  │                             │
  ▼                             ▼  MessageTransport (protocol)
 storage/  SQLite              network/  LxmfService · NetworkController · MembershipCheck
                                         private_interfaces · CapabilityQuery · rns_compat
                                         gate · outbound_interface · connector · guard
                                         │                      │
                                         ▼                      ▼
                                      RNS / LXMF             tor/ ── tor.exe

 updates/  metadata · github · download · package · installation · handover · first_start
                 ▲ used by UpdateService, and without any network by updater/ (HermitUpdater.exe)
```

`HermitApplication` creates and connects everything. The desktop application and
`tools/network_probe.py` use the same class, so the network can be tested without a window.
`core/services.py` connects everything that needs an identity, and dispatches received events.

## Network profiles

One process uses exactly one profile, because Reticulum can only start once per process.

| Path below the data directory | Content |
|---|---|
| `identity`, `database\hermit.db`, `reticulum`, `lxmf` | The original public profile, at the same place as in version 0.1 |
| `profiles\<id>\…` | The same four things for every other profile. The id is random |
| `tor` | Data of the Tor process of this profile, only if it uses Tor. Contains no key of an onion address |
| `database\profiles.db` | List of profiles, encrypted network passwords and onion keys, shared preferences |
| `updates` | Signed list of versions, downloads, copy of the updater. Never contains anything about the user |
| `logs`, `profile.lock` | Once for all profiles |

`ProfileService` creates all files of a profile before it appears in the list, so there are no half
profiles. If the data of a selected profile are missing, Hermit stops with an error and does not open
another one. Switching closes the profile, releases the lock, and starts a new process
(`restart.py`).

## Which connections are allowed

`core/network_policy.py` derives a `NetworkPolicy` from the profile alone. `NetworkConfig.for_profile` is the only
place that turns it into connections. Every interface asks the policy again when it is created, and with Tor
`network/guard.py` also refuses every other socket operation of the process. There is no function that
relaxes a policy while Hermit runs. See [TOR.md](TOR.md#kill-switch).

The configuration of a private network never contains anything from the public settings. Its only
interface is added by `network/private_interfaces.py` after the start, together with the
access code, so the password is not written to a file. The listener refuses connections until
the code is set. `network/membership.py` proves that the other side has the same access data.
`network/heartbeat.py` lets a member ask the host after a minute of silence. Without an answer for 40 seconds, the
connection is opened again, because nobody may have said that the other side is gone.

## Threads

| Thread | Work |
|---|---|
| Qt main thread | Interface, and short database calls |
| `hermit-startup` | Loads the libraries, opens the profile and starts the services, then ends |
| `hermit-network` | Starts Reticulum and LXMF, polls the status every second, announces, stops |
| `hermit-outbound` | State machine of outgoing messages |
| `hermit-events` | Repeats waiting events such as receipts and membership changes |
| `hermit-address` | One-time proof of work of a new address |
| `hermit-tor` | Starts, watches and ends the Tor process |
| `hermit-onion-test` | Connects the host of an onion network to its own address |
| `hermit-discovery` | Tells the interface about announcements, and saves them |
| `hermit-updates` | Checks for versions, downloads, verifies, and prepares the hand-over |
| `hermit-endpoint` | "Test connection" for a public node, only after a click |
| RNS and LXMF threads | Call Hermit when a message, proof or announcement arrives |

All of them share one SQLite connection behind a lock. Events are published on the thread on
which something happens. `EventBridge` turns them into a Qt signal, and the main window is
connected with a queued connection.

## Start and shutdown

1. Read the preferences for the animation, without changing the database
   (`config/start_preferences.py`), and show the splash screen.
2. On the thread `hermit-startup`: create the data directory and take the profile lock. A second
   process stops here. Open the log file and the database, migrate the schema and load the
   identity. If there is a profile, start the services. The network has its own thread.
3. Create the main window on the Qt thread while the picture of the animation rests.
4. Fade to onboarding or the main window when it is ready and the animation has ended.
5. Messages that were interrupted by the last shutdown get a truthful state. Messages that
   were not transmitted become `FAILED`, transmitted ones `UNKNOWN`. Nothing is sent again
   without the user.

After the window has closed, the network stops first, then the outbound worker, which still
stores the last results, then the database. The lock is released at the end.

### Start animation

| File | Task |
|---|---|
| `ui/startup.py` | Connects the start of the application, the splash screen and the window |
| `ui/splash_screen.py` | Window, time, skipping, and the fade to the main window |
| `ui/animations/startup_animation.py` | Paints the picture for a given time, without any state |
| `resources/brand/splash` | Section of the original logo and masks, made by `tools/make_splash_assets.py` |

The masks divide the logo into the figures and two ribbons. Added together they are the original
again, so the last picture is the logo itself. Each ribbon also has a map with the position along
the ribbon. A colour table for this map decides for each picture which part is visible, so the
growing ribbon and the travelling light follow the painted folds without work on single pixels.

One `QVariantAnimation` drives everything. After the end no timer is left. The animation never
waits for a network, and it shows no network state. If the profile takes longer, the complete logo
stays with the text "Opening your profile…". An error closes the splash screen and is shown in a
dialog.

## Outgoing messages

```text
PENDING ──► DISCOVERING ──► SENDING ──► DELIVERED
   │             │             ├──────► UNKNOWN   transmitted, not confirmed
   └─────────────┴─────────────┴──────► FAILED    not transmitted or refused
```

- `PENDING`: no usable interface, at most 45 seconds. Without a limit if the profile uses Tor.
- `DISCOVERING`: the key or the route is unknown, at most 120 seconds, with one path request
  every 20 seconds.
- `SENDING`: LXMF has the message and retries on its own.
- `DELIVERED` is final. A late confirmation also wins over `FAILED` and `UNKNOWN`.

A retry uses the original timestamp. LXMF derives the message id from the content and the
timestamp, so the recipient recognises a repetition as a duplicate. Each attempt has a number,
and late failures of older attempts are ignored.

## Incoming messages

LXMF confirms a message to the sender before Hermit processes it. Hermit therefore writes it to
the database before the callback returns.

1. Invalid signature: discarded, and the interface shows a note.
2. Unknown key: the original bytes are held back in the `quarantine` table and a path is
   requested. As soon as the sender is announced or identifies itself on the link, the
   signature is checked again.
3. Valid text: the privacy settings decide whether an unknown sender is discarded, becomes a
   request or becomes a contact.
4. Valid event of the [Hermit protocol](HERMIT_PROTOCOL.md): `core/protocol.py` checks the
   format, and the responsible service checks whether the sender is entitled. Events never appear as
   text.

## Read receipts

`ui/conversation_view.py` decides which messages are really visible. `core/receipts.py` decides
whether a receipt may be sent, collects several of them, and gives them to the outbox. A received
receipt only counts for messages that were sent to exactly this sender.

## Groups

`GroupService` maintains memberships, `GroupMessages` texts. A group message is one row in `messages`
and one row per recipient in `message_recipients`. The outbound worker treats every recipient like
a separate message with its own states. The row in `messages` only contains the summary. Right before a
copy is sent, `Outgoing.refusal` checks again that the recipient is still a member. See
[GROUP_MESSAGING.md](GROUP_MESSAGING.md).

## Database

`storage/migrations.py` contains the schema as a list of steps. `PRAGMA user_version` stores
how many were applied. Each step runs in one transaction. A database of a newer version is
refused. All SQL statements use parameters.

Before existing data are converted, a copy is written beside the database, for example `database\hermit.db.v2.bak`. If the
conversion fails, everything is rolled back and the error names the copy. Hermit never deletes the
copy, because it contains the message history. Delete it yourself when you no longer need it.

## Tor

| File in `network/tor` | Task |
|---|---|
| `bundle.py` | Finds the program and compares it with the pinned checksums |
| `configuration.py` | Writes `torrc`. Both ports are only on this computer, and Tor chooses them |
| `control.py` | The control protocol with SAFECOOKIE |
| `manager.py` | One process: start, state, restart, end, and connections through its SOCKS port |
| `onion_service.py` | Creates and removes the onion service, and knows whether it is published |

`network/connector.py` opens all outgoing TCP connections, directly or through Tor. `network/outbound_interface.py` gives
them to Reticulum. More in [TOR.md](TOR.md) and [ONION_SERVICES.md](ONION_SERVICES.md).

## Access to a hosted network

`core/access_service.py` stores invitations and members and decides about every visitor. `network/gate.py` does the
exchange with the visitor, before Reticulum gets the connection. See [INVITATIONS.md](INVITATIONS.md).

## Discovery

`network/lxmf_service.py` receives LXMF announcements. `core/discovery_service.py` keeps them in memory, limits them, and
saves them if the user wants that. See [DISCOVERY.md](DISCOVERY.md).

## Replies

`messages` contains no quotations. The table `message_replies` names the original with an identifier that both sides know, and
every query looks for it in the same conversation. `OutboundWorker` decides with `Capabilities` whether a recipient gets
the reference or a quotation as text. See [REPLIES.md](REPLIES.md).

## Updates

`UpdateService` belongs to the application and not to a profile, but its `UpdatePolicy` comes from the active network.
`network/update_transport.py` is the only part that opens connections, with `connector.py` like everything else. `HermitUpdater.exe` is a
separate program from the same source code: `updater/` uses `updates/` and the standard library, and imports neither Qt nor RNS nor anything
from `network`. A test checks this. The versions of a program lie side by side in `app-<version>`, and
`Hermit.exe` is the switch between them. See [UPDATES.md](UPDATES.md) and [UPDATE_SECURITY.md](UPDATE_SECURITY.md).

`main.py` looks at `.hermit-update\journal.json` with `updates/first_start.py` before it opens the data. python-tuf is only loaded when
something is verified, so the start does not take longer.

## Libraries

`network/rns_compat.py` contains the adaptations of RNS, and `_Router` in
`network/lxmf_service.py` those of LXMF, together with their reasons. The version ranges in
`pyproject.toml` are narrow because of them.
