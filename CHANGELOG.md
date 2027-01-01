# Changelog

## 0.3.1-alpha.1 — 2027-01-01

### Added

- Updates: Hermit looks for new versions on GitHub, shows what is new, and installs them after your confirmation.
  A button in the sidebar appears when there is one, and stays until it is installed or skipped
- Every update is verified before it is installed: a signature of the developer with [The Update Framework](https://theupdateframework.io),
  size, SHA-256, version and platform. Older, changed or unsigned versions are refused, also if GitHub itself was attacked
- A separate helper installs the version while Hermit is closed. If the new version does not start properly, the previous
  one comes back with its data. An interrupted update is continued or undone at the next start
- **Settings**, **Updates**: automatic checks and their frequency, automatic downloads, notifications, the channels
  Stable, Beta and Alpha, and a list of all versions
- Update connections follow the active network. With Tor they only go through Tor. Local networks never look for
  updates, and private networks only do it with your permission
- Replies to a single message in conversations and groups, with a quotation above the text. A click on the quotation
  leads to the original, and a button leads back
- Replies wait like other messages while there is no connection, and keep their original
- Drafts are kept for each conversation, together with the message that they answer

### Changed

- The folder of Hermit has another structure. The files of a version, including Tor, are in one folder with its number,
  for example `app-0.3.1-alpha.1`
- Before anything is sent to GitHub, Hermit explains it once in the sidebar. Automatic checks begin after that
- The databases are converted at the first start. Copies of the old ones are kept and never deleted by Hermit

### Fixed

- Starting and stopping Tor at the same moment could leave a connection that never became ready
- A member of a private network often did not notice that the host was gone, for example after a power failure or because its
  Tor program had ended. Hermit showed "connected" for many minutes, and messages were lost in this connection. Now
  it asks a silent host, notices this in less than two minutes, and connects again
- If the Tor program was ended while it was starting, for example by a virus scanner, Hermit blamed its configuration and did
  not start it again by itself. Nothing was sent without Tor
- Hermit could stop reacting when a long conversation was scrolled while messages arrived
- After a connection was replaced, for example because Tor had restarted, Hermit could take the silence of the old one for the
  answer that the other program supports neither replies nor read receipts, and believed it for twelve hours
- Screen readers could not find the button that leads to new messages
- On a busy computer, opening a conversation could send read receipts for messages that had not been visible
- While earlier messages were loaded or a message was deleted, another part of the conversation could flash up for a moment

### Known limitations

- Version 0.3.0 cannot update itself. Unpack this version once by hand. Your data are used again
- Updates only work in versions that contain the key of the developer. **Settings**, **Updates** says whether yours does
- Other LXMF programs that do not know replies show the quotation as normal text above the answer
- The program has no signature of Windows, so Windows may warn before the first start

## 0.3.0-alpha.1 — 2026-12-26

### Added

- Tor is part of Hermit. A network can use it instead of a direct connection. The unchanged program of the
  Tor Project (Tor 0.4.9.18) is verified, started and stopped by Hermit. No Tor Browser is needed
- Kill switch: a network that uses Tor never connects directly, uses no local discovery and looks up no
  names outside of Tor. Messages wait until Tor is back
- Private onion networks: one member hosts a network that others reach through Tor, without router settings
  and without showing an IP address. The onion address stays the same after a restart
- Invitations as a link or QR code, with expiration, a maximum number of uses, approval by the host and
  revocation. The host can remove single members. Every connection is checked before Reticulum sees it
- Discovery: a list of the users who have announced their address in the open network, with search, filters
  and details. You can write to them without typing an address. It sends nothing and is not saved by default
- Sections for messages, contacts and Discovery in the sidebar
- Details of the connection, after a click on the status: transport, Tor, onion service, kill switch
- "Include display name" decides whether announcements contain your name
- Release archives are compared with a list of expected files and get a SHA-256

### Changed

- New hosted networks let in invited people by default. The password alone still works for existing
  networks, and can be chosen for new ones
- "Join Network" first asks for an invitation. **Enter network details manually** opens the old form
- The status names the kind of connection, for example "Public TCP connected" or "Private Onion Network"
- "Announce now" can be used every 30 seconds
- The databases are converted at the first start. Copies of the old ones are kept and never deleted by
  Hermit. Version 0.2 cannot open the new databases

### Known limitations

- Hermit was tested on one computer with the real Tor network, but not between two computers, not with
  public Reticulum nodes and not with other LXMF programs. See [TESTING](docs/TESTING.md)
- Tor bridges are not supported, so Hermit does not connect where Tor is blocked
- QR codes are read from pictures and from the screen, not with a camera
- Networks with a shared password and local networks have no expiration, revocation or removal of
  single members, because nobody could enforce it
- Another transport or network needs a restart
- The program is not signed

## 0.2.0-alpha.1 — 2026-12-25

### Added

- Private networks, protected with Interface Access Codes of Reticulum: on the local network, or hosted by
  one member over TCP. Hermit shows a network as connected only after the other side has proved that
  it has the same access data
- Network profiles with separate identities, contacts, groups, histories and settings, and a Local Only
  mode. Hermit restarts to switch between them and never changes the network on its own
- Groups of up to 32 people without a server, with invitations, removal, leaving, and the
  delivery state of every recipient
- Read receipts, off by default, only for messages that were really visible
- Settings for unknown senders, and blocking of users
- Automatic announcements can be switched off, and are off in new profiles. "Announce now" sends one
- Editable list of public nodes with their ports, and a connection test
- Keyboard shortcut Ctrl+G for a new group

### Changed

- "New contact" is now in the menu "New conversation"
- Ignored senders of version 0.1 are now blocked users, who can be unblocked in the settings
- The appearance settings apply to all network profiles
- The database is converted at the first start. A copy of the old one is kept and never deleted by Hermit.
  Version 0.1 cannot open the new database

### Fixed

- Outgoing messages use a connection that the other person has already opened, so somebody who is not
  announced gets answers

### Removed

- The option "Reduce motion". The start animation can still be turned off, and a stored value of
  the old option is ignored.

## 0.1.0-alpha.1 — unreleased

First version.

### Added

- Onboarding with a display name and a persistent identity, protected with Windows DPAPI
- Contacts with validation of LXMF addresses, message requests, and ignoring of senders
- One-to-one text messages over LXMF with truthful delivery states and manual retry
- Automatic discovery on the local network, and an optional TCP endpoint
- Message history in SQLite with schema migrations
- Settings for profile, network and appearance
- Animated start with the Hermit logo, which can be skipped or turned off
- Command line tool `tools/network_probe.py` for network tests without the interface
- Windows build with PyInstaller and an automatic test of the result

### Workarounds for the libraries

Described in `src/hermit/network/rns_compat.py` and in `_Router` in
`src/hermit/network/lxmf_service.py`. The most important ones for users:

- RNS could lose the confirmation of a delivered message on fast networks. Messages then
  showed "Sending message" for up to half a minute.
- The proof of work made the interface slow: opening the settings took up to three seconds.
- LXMF could miss an immediate answer to a first message. It then arrived only with a retry.
- The proof of work for a new address blocked the search for recipients.
- An interface that could not be started closed the whole program.
