# Roadmap

Nothing here is promised, and none of it is part of the current version.

## Before a first public release

- Signing keys of the owner, a public place for the releases, and the first update from GitHub that an existing copy has
  installed (see [RELEASE_PROCESS.md](RELEASE_PROCESS.md))
- Tests with two computers on a local network and over the Internet (see TESTING.md)
- Interoperability tests with Sideband and MeshChatX
- Decision about the licence
- Windows build with an Authenticode signature
- Export and import of the identity with a password, to move to another computer

## Next steps

- Encryption of the message history
- Propagation nodes, so that messages reach people who are offline
- Translations, starting with Russian. All texts are already in `ui/strings.py`
- Desktop notifications
- Several networks at the same time, with one process for each
- Transfer of the ownership of a group
- Bridges for Tor, for places where Tor is blocked
- An own check that notices a dead connection through Tor sooner
- QR codes with a camera

## Later

- Linux and macOS packages, also with updates
- Attachments
