# Hermit

Hermit is a decentralized messenger for private text messages between two people or in small
groups. It has no servers, no accounts and no phone numbers. Messages travel over [Reticulum](https://reticulum.network)
and use the [LXMF](https://github.com/markqvist/LXMF) message format.

**Version:** 0.3.1-alpha.1 (experimental) · **Platform:** Windows 11

> Hermit has not been audited. Messages are encrypted in transit, but the **message history on
> your device is not encrypted**. Hermit can use Tor, but it does not promise anonymity. Read
> [SECURITY.md](SECURITY.md) before you rely on it.

## What it can do

- Create an identity that is stored only on your device and survives restarts
- Manage contacts, also without a network connection
- Send and receive text messages, with a delivery status based on real LXMF confirmations
- Hold message requests from strangers until you accept or ignore them
- Find other nodes on the local network automatically
- Connect to a Reticulum TCP endpoint of your choice, for example over the Internet
- Use [Tor](docs/TOR.md), which is part of Hermit, with a kill switch against direct connections
- Create, host and join [private networks](docs/PRIVATE_NETWORKS.md), each with its own identity, contacts and
  history. An [onion network](docs/ONION_SERVICES.md) works behind every router
- [Invite people](docs/INVITATIONS.md) with a link or QR code, decide about every request, and remove members
- [Discover](docs/DISCOVERY.md) users who have announced themselves in the open network
- Write in [groups](docs/GROUP_MESSAGING.md) of up to 32 people, with the delivery state of every
  recipient
- [Reply](docs/REPLIES.md) to a message, in conversations and groups
- Send and receive read receipts, if both sides want that
- Decide who can write to you, and when your address is announced ([privacy](docs/PRIVACY.md))

- Find, verify and install [new versions](docs/UPDATES.md), only after your confirmation and never around Tor

It deliberately does not have files, calls, or sync between devices.

## Technology

| Component | Tested version |
|---|---|
| Python | 3.12.10 |
| Reticulum (`rns`) | 1.6.2 |
| LXMF (`lxmf`) | 1.3.2 |
| Qt for Python (`PySide6-Essentials`) | 6.12.1 |
| platformdirs | 4.16.0 |
| Tor (from the Tor Expert Bundle 16.0.4) | 0.4.9.18 |
| python-socks | 3.2.2 |
| zxing-cpp | 3.2.2 |
| [python-tuf](https://github.com/theupdateframework/python-tuf) | 7.0.1 |
| SQLite | part of Python |

All versions of the tested environment are listed in `requirements-lock.txt`, together with their checksums.

## Install and start from source

Python 3.12 is required. In PowerShell, inside the project folder:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m hermit
```

To use Tor from source, run `.venv\Scripts\python.exe tools\fetch_tor.py` once. It downloads the program from the Tor
Project and checks its signature. See [docs/BUILDING.md](docs/BUILDING.md).

Options:

| Option | Meaning |
|---|---|
| `--data-dir PATH` | Use another folder, which is a separate profile |
| `--debug` | Write detailed log files |
| `--version` | Print the version |

## Updates

Hermit looks for new versions on GitHub, but not before you have answered its first question about that. GitHub then sees the IP address
of your computer, or with Tor the address of a Tor exit. Nothing else about you is sent. You can switch the checks off or start them
yourself under **Settings**, **Updates**. A version is only installed if it is signed by the developer, and Hermit goes back to
the previous one if it does not start. Your identity, contacts, messages and networks stay as they are.

Version 0.3.0 and older ones cannot update themselves. Close Hermit, and unpack the new archive into a new folder. The same data
are used again. More in [docs/UPDATES.md](docs/UPDATES.md).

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

Open **Settings → Network**, choose the transport **Direct TCP** or **Tor**, enable **Connect to a public node**, and
choose one from the list or enter another host and port. Both people should use the same endpoint. Select **Apply
settings** and restart Hermit. Hermit never connects to a node on its own. More in
[docs/NETWORKING.md](docs/NETWORKING.md).

Automatic announcements are off in new profiles. The public network then only finds you after **Announce
now** in the network settings. Whoever writes first does not need that.

### In a private network

One person selects **Settings → Network → Create Network** and **Host Private Onion Network**, then **Create
invitation**. The others select **Join Network** and paste the link. No server, VPN or router setting is needed. Step by
step: [docs/ONION_SERVICES.md](docs/ONION_SERVICES.md). Networks without Tor are described in
[docs/PRIVATE_NETWORKS.md](docs/PRIVATE_NETWORKS.md).

## Try it with two users on one computer

See "Two users on one computer" in [docs/TESTING.md](docs/TESTING.md).

## Your data

Everything is stored in `%LOCALAPPDATA%\Hermit\`. **Settings → About** opens the folder.

| Path | Content |
|---|---|
| `identity\identity` | Your private key, protected with Windows DPAPI |
| `database\hermit.db` | Contacts, groups, messages and settings, **not encrypted** |
| `database\*.bak` | Only after an update: the unchanged old databases. Hermit never deletes them. Delete them yourself when the new version works |
| `database\profiles.db` | List of networks. Network passwords and the keys of onion addresses are protected with DPAPI |
| `tor\` | Data of Tor, only if the profile uses it |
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
.venv\Scripts\python.exe -m pytest -m tor -n 3        # uses the real Tor network, never runs by default
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format .
.venv\Scripts\python.exe tools\network_probe.py --help
```

The first run of the network tests takes a few minutes, because it computes the proof of work
for four test addresses.

### Build the Windows application

```powershell
powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1 -Release
```

The result is `dist\Hermit\Hermit.exe` and an archive in `releases` with its SHA-256. Copy the complete folder, not only
the exe file. The script also starts the application and checks it. An existing build or archive is not deleted, but
renamed. The file is not signed, so Windows SmartScreen may show a warning on other computers. Everything else, also how
to update Tor, is in [docs/BUILDING.md](docs/BUILDING.md).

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
| [TOR](docs/TOR.md) | Integrated Tor, kill switch, what Tor protects and what not |
| [PRIVATE_NETWORKS](docs/PRIVATE_NETWORKS.md) | Create, host, join, router and VPN, protection |
| [ONION_SERVICES](docs/ONION_SERVICES.md) | Private networks through Tor |
| [INVITATIONS](docs/INVITATIONS.md) | Links, QR codes, approval, revocation, members, format |
| [DISCOVERY](docs/DISCOVERY.md) | Who has announced an address, and what is stored |
| [GROUP_MESSAGING](docs/GROUP_MESSAGING.md) | Groups, delivery, membership, limits |
| [PRIVACY](docs/PRIVACY.md) | Who can write, blocking, read receipts, announcements |
| [REPLIES](docs/REPLIES.md) | Replies, their identifiers and format, missing originals |
| [UPDATES](docs/UPDATES.md) | Search, channels, Tor, installation, restoration, problems |
| [UPDATE_SECURITY](docs/UPDATE_SECURITY.md) | What is verified, against which attacks, and what does not help |
| [SIGNING](docs/SIGNING.md) | Keys of the developer: create, use, renew, replace |
| [RELEASE_PROCESS](docs/RELEASE_PROCESS.md) | Publish a version, workflows, broken releases |
| [HERMIT_PROTOCOL](docs/HERMIT_PROTOCOL.md) | Format of the events, compatibility with LXMF |
| [TESTING](docs/TESTING.md) | Automatic and manual tests, results |
| [BUILDING](docs/BUILDING.md) | Build, release check, update of Tor, distribution |
| [Guide in Russian](Hermit_0.3.1_User_Guide_RU.txt) | Updates and replies for users |
| [Release guide in Russian](Hermit_Release_Guide_RU.txt) | Publish a version, with every command |
| [Test guide in Russian](Hermit_0.3.0_Test_Guide_RU.txt) | Private networks and Tor with friends |

## Known limitations

- Both people have to be online at the same time. Propagation nodes are not supported.
- Tor bridges are not supported, and QR codes cannot be read with a camera.
- Another network and changed network settings need a restart, because Reticulum can only start once
  per process. You are only reachable in the network that is open.
- Removing a group member takes effect when the other members have learned of it.
- Only one Reticulum program per computer can use local discovery. If Sideband, MeshChatX or
  `rnsd` is running, Hermit reports this and still works over TCP.
- If the recipient has just restarted, a delivery can take up to half a minute.
- A reply shows its original only on devices that have it. Nobody is asked for missing messages.
- Updates work only on Windows, and only if the folder of Hermit is writable.
- The interface is only available in English.

## Troubleshooting

| Problem | What to do |
|---|---|
| "No other nodes found yet" | Check that both computers are in the same network, that the network profile in Windows is "Private", and that the firewall allows Hermit |
| "Searching for recipient" does not end | Compare the address. Check that the other person is online and uses the same endpoint. Right after a first launch, their address may still be in preparation |
| "The endpoint refused the connection" | The endpoint is not running, or the port is wrong |
| "Connected — private network not verified" | Compare the network identifier and the password with the host |
| Others cannot write to you first in the public network | Select **Announce now**, or switch automatic announcements on |
| "Connection blocked" | Tor is not available. Hermit waits and does not connect directly. See [docs/TOR.md](docs/TOR.md#problems) |
| "Access refused" | Ask the host for a new invitation |
| "Hermit could not check for updates", or an update was undone | See [docs/UPDATES.md](docs/UPDATES.md#problems) |
| "This Hermit profile is already in use" | Close the other Hermit window |
| Hermit cannot start because of the identity file | Restore the file from a backup. Hermit never replaces it on its own |

Log files are in `%LOCALAPPDATA%\Hermit\logs`. Start with `--debug` for more detail.

## Roadmap and licence

Plans are in [docs/ROADMAP.md](docs/ROADMAP.md).

**No licence has been chosen for Hermit yet**, so all rights are reserved until the project
owner decides. RNS and LXMF use the *Reticulum License*, which restricts the field of use and
is therefore not compatible with the GPL. PySide6 is available under the LGPL-3.0. Check
these terms before you distribute the application. All components are listed in
[THIRD_PARTY_NOTICES.txt](tools/distribution/THIRD_PARTY_NOTICES.txt).
