# Changelog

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
