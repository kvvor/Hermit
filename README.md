# Hermit

Hermit is a decentralized messenger for private text messages between two people or in small
groups. It has no servers, no accounts and no phone numbers. Messages travel over [Reticulum](https://reticulum.network)
and use the [LXMF](https://github.com/markqvist/LXMF) message format.

**Version:** 0.2.0-alpha.1 (experimental) · **Platform:** Windows 11

> Hermit has not been audited. Messages are encrypted in transit, but the **message history on
> your device is not encrypted**. Hermit is not an anonymity tool. Read [SECURITY.md](SECURITY.md)
> before you rely on it.

## What it can do

- Create an identity that is stored only on your device and survives restarts
- Manage contacts, also without a network connection
- Send and receive text messages, with a delivery status based on real LXMF confirmations
- Hold message requests from strangers until you accept or ignore them
- Find other nodes on the local network automatically
- Connect to a Reticulum TCP endpoint of your choice, for example over the Internet
- Create, host and join [private networks](docs/PRIVATE_NETWORKS.md) with a password, each with
  its own identity, contacts and history
- Write in [groups](docs/GROUP_MESSAGING.md) of up to 32 people, with the delivery state of every
  recipient
- Send and receive read receipts, if both sides want that
- Decide who can write to you, and when your address is announced ([privacy](docs/PRIVACY.md))

It deliberately does not have files, calls, or sync between devices.

## Technology

| Component | Tested version |
|---|---|
| Python | 3.12.10 |
| Reticulum (`rns`) | 1.6.2 |
| LXMF (`lxmf`) | 1.3.2 |
| Qt for Python (`PySide6-Essentials`) | 6.12.1 |
| platformdirs | 4.16.0 |
| SQLite | part of Python |

All versions of the tested environment are listed in `requirements-lock.txt`.

## Install and start from source

Python 3.12 is required. In PowerShell, inside the project folder:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m hermit
```

Options:

| Option | Meaning |
|---|---|
| `--data-dir PATH` | Use another folder, which is a separate profile |
| `--debug` | Write detailed log files |
| `--version` | Print the version |

## First launch

1. Choose a display name and select **Create Identity**.
2. Hermit shows your **LXMF address**, 32 characters such as `b7d86cc793ee71882b894bcd7d41c653`.
   Copy it and give it to the people who should be able to write to you.

Hermit then prepares your address once. Reticulum requires a proof of work for every address
as a protection against spam. The duration is random, from a few seconds to several minutes, and it runs in
the background. You can already add contacts and send messages in the meantime.

## Exchange messages

1. Select **New conversation → New contact** (Ctrl+N) and enter a name and the LXMF address of the
   other person.
2. Select the contact, type a message and press Enter. Shift+Enter starts a new line.
3. The status below the message changes to **Delivered** only when the recipient's device has
   confirmed it.

Both devices must be running and connected to the same Reticulum network. Hermit does not
store messages on servers, so a message to somebody who is offline fails and can be repeated
with **Retry**.

| Status | Meaning |
|---|---|
| Waiting to send | No network connection yet |
| Searching for recipient | Looking for a route and the recipient's key |
| Sending message | Handed over to the network, not confirmed yet |
| Delivered | Confirmed by the recipient's device. This does not mean that it was read |
| Read | The recipient's Hermit has reported that the message was displayed. Only if the recipient allows it |
| Delivered 3/4 · Read 2/4 | The same in a group, for all recipients. **Info** shows each of them |
| Delivery failed | Not delivered. You can retry |
| Delivery status unknown | Transmitted, but not confirmed. It may have arrived |

### On a local network

Nothing has to be configured. Both computers must be in the same network. When Windows asks
whether Hermit may communicate, allow it for **private networks**. Guest networks and some
access points block traffic between devices.

### Over the Internet

Open **Settings → Network**, enable the TCP connection, and choose a public node from the list or enter
another host and port. Both people should use the same endpoint. Select **Apply settings** and restart
Hermit. Hermit never connects to a node on its own. More in
[docs/NETWORKING.md](docs/NETWORKING.md).

Automatic announcements are off in new profiles. The public network then only finds you after **Announce
now** in the network settings. Whoever writes first does not need that.

### In a private network

One person selects **Settings → Network → Create Network**, the others **Join Network**. No server is
needed on a local network or with a common VPN. Step by step:
[docs/PRIVATE_NETWORKS.md](docs/PRIVATE_NETWORKS.md).

## Try it with two users on one computer

See "Two users on one computer" in [docs/TESTING.md](docs/TESTING.md).

## Your data

Everything is stored in `%LOCALAPPDATA%\Hermit\`. **Settings → About** opens the folder.

| Path | Content |
|---|---|
| `identity\identity` | Your private key, protected with Windows DPAPI |
| `database\hermit.db` | Contacts, groups, messages and settings, **not encrypted** |
| `database\hermit.db.v1.bak` | Only after an update from version 0.1: the unchanged old database. Hermit never deletes it. Delete it yourself when the new version works |
| `database\profiles.db` | List of networks. The network passwords in it are protected with DPAPI |
| `profiles\` | One folder with identity, database and network state for every other network |
| `reticulum\`, `lxmf\` | Network state |
| `logs\` | Log files without message texts and complete addresses |

If the identity file is lost, your address is lost. The protected file can only be opened by
the same Windows user on the same computer. There is no export function yet.

## Development

```powershell
.venv\Scripts\python.exe -m pytest                   # everything
.venv\Scripts\python.exe -m pytest -m "not network"  # fast tests only
.venv\Scripts\python.exe -m pytest -n auto           # in parallel
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format .
.venv\Scripts\python.exe tools\network_probe.py --help
```

The first run of the network tests takes a few minutes, because it computes the proof of work
for four test addresses.

### Build the Windows application

```powershell
powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1
```

The result is `dist\Hermit\Hermit.exe`. Copy the complete `dist\Hermit` folder, not only the
exe file. The script also starts the application and checks it. An existing build is not deleted, but
renamed to `dist\Hermit-<version>-<time>`. The file is not signed, so Windows SmartScreen may show a
warning on other computers.

`tools\packaged_test.ps1` uses two copies of the built program like two people. It takes about two
minutes, during which its windows need the focus.

### Startup animation

The animation takes about 2.5 seconds, while the profile and the network stack are opened in the
background. Esc, Enter or a click skips it. It can be turned off in **Settings → Appearance**. The
connection of the two hermits is symbolic and says nothing about the network.

Its layers are made from `logo_Hermit.png`. They are only needed again if the logo changes:

```powershell
.venv\Scripts\python.exe tools\make_splash_assets.py
```

### Project structure

```text
src/hermit/
  main.py          start of the desktop application
  application.py   connects all services, contains no user interface code
  core/            rules for identity, contacts and messages
  models/          plain data types
  network/         the only code that uses Reticulum and LXMF
  storage/         SQLite database
  config/          data directory and settings
  ui/              PySide6 interface
  resources/       logo, icons and style sheet
tests/             unit, ui and integration (real network) tests
tools/             command line probe, build and asset scripts
docs/              see below
```

### Documents

| Document | Content |
|---|---|
| [ARCHITECTURE](docs/ARCHITECTURE.md) | Layers, threads, profiles, database |
| [NETWORKING](docs/NETWORKING.md) | Public network, nodes, own endpoint, command line probe |
| [PRIVATE_NETWORKS](docs/PRIVATE_NETWORKS.md) | Create, host, join, router and VPN, protection |
| [GROUP_MESSAGING](docs/GROUP_MESSAGING.md) | Groups, delivery, membership, limits |
| [PRIVACY](docs/PRIVACY.md) | Who can write, blocking, read receipts, announcements |
| [HERMIT_PROTOCOL](docs/HERMIT_PROTOCOL.md) | Format of the events, compatibility with LXMF |
| [TESTING](docs/TESTING.md) | Automatic and manual tests, results |

## Known limitations

- Both people have to be online at the same time. Propagation nodes are not supported.
- Another network and changed network settings need a restart, because Reticulum can only start once
  per process. You are only reachable in the network that is open.
- Removing a group member takes effect when the other members have learned of it.
- Only one Reticulum program per computer can use local discovery. If Sideband, MeshChatX or
  `rnsd` is running, Hermit reports this and still works over TCP.
- If the recipient has just restarted, a delivery can take up to half a minute.
- The interface is only available in English.

## Troubleshooting

| Problem | What to do |
|---|---|
| "No other nodes found yet" | Check that both computers are in the same network, that the network profile in Windows is "Private", and that the firewall allows Hermit |
| "Searching for recipient" does not end | Compare the address. Check that the other person is online and uses the same endpoint. Right after a first launch, their address may still be in preparation |
| "The endpoint refused the connection" | The endpoint is not running, or the port is wrong |
| "TCP connected — private network not verified" | Compare the network identifier and the password with the host |
| Others cannot write to you first in the public network | Select **Announce now**, or switch automatic announcements on |
| "This Hermit profile is already in use" | Close the other Hermit window |
| Hermit cannot start because of the identity file | Restore the file from a backup. Hermit never replaces it on its own |

Log files are in `%LOCALAPPDATA%\Hermit\logs`. Start with `--debug` for more detail.

## Roadmap and licence

Plans are in [docs/ROADMAP.md](docs/ROADMAP.md).

**No licence has been chosen for Hermit yet**, so all rights are reserved until the project
owner decides. RNS and LXMF use the *Reticulum License*, which restricts the field of use and
is therefore not compatible with the GPL. PySide6 is available under the LGPL-3.0. Check
these terms before you distribute the application.
