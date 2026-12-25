# Architecture

```text
 ui/  (PySide6, Qt thread)
  │   calls services            ▲ events, queued by EventBridge
  ▼                             │
 application.py ─────────── core/events.py
  │
 core/  ContactService · MessagingService · OutboundWorker · IdentityStore
  │                             │
  ▼                             ▼  MessageTransport (protocol)
 storage/  SQLite              network/  LxmfService · NetworkController · rns_compat
                                         │
                                         ▼
                                      RNS / LXMF
```

`HermitApplication` creates and connects everything. The desktop application and
`tools/network_probe.py` use the same class, so the network can be tested without a window.

## Threads

| Thread | Work |
|---|---|
| Qt main thread | Interface, and short database calls |
| `hermit-startup` | Loads the libraries, opens the profile and starts the services, then ends |
| `hermit-network` | Starts Reticulum and LXMF, polls the status every second, announces, stops |
| `hermit-outbound` | State machine of outgoing messages |
| `hermit-address` | One-time proof of work of a new address |
| RNS and LXMF threads | Call Hermit when a message, proof or announcement arrives |

All of them share one SQLite connection behind a lock. Events are published on the thread on
which something happens. `EventBridge` turns them into a Qt signal, and the main window is
connected with a queued connection.

## Start and shutdown

1. Read the three preferences for the animation, without changing the database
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

- `PENDING`: no usable interface, at most 45 seconds.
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
3. Valid: stored. An unknown sender becomes a message request.

## Database

`storage/migrations.py` contains the schema as a list of steps. `PRAGMA user_version` stores
how many were applied. Each step runs in one transaction. A database of a newer version is
refused. All SQL statements use parameters.

## Libraries

`network/rns_compat.py` contains the adaptations of RNS, and `_Router` in
`network/lxmf_service.py` those of LXMF, together with their reasons. The version ranges in
`pyproject.toml` are narrow because of them.
