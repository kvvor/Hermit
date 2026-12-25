# Changelog

## 0.2.0-alpha.1 — unreleased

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
