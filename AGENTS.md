# Notes for developers and coding agents

Read `docs/ARCHITECTURE.md` first. The rules below protect decisions that are easy to break.

## Commands

```powershell
.venv\Scripts\python.exe -m pytest -n auto
.venv\Scripts\python.exe -m pytest -m "not network"   # without real Reticulum processes
.venv\Scripts\python.exe -m pytest -m tor -n 3         # real Tor network, only runs if asked for
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format .
powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1
powershell -ExecutionPolicy Bypass -File tools\packaged_test.ps1       # opens windows for two minutes
powershell -ExecutionPolicy Bypass -File tools\packaged_tor_test.ps1   # the same with the real Tor network
powershell -ExecutionPolicy Bypass -File tools\packaged_update_test.ps1 DIRECTORY   # needs builds, see docs/TESTING.md
powershell -ExecutionPolicy Bypass -File tools\packaged_github_test.ps1 SCENARIO     # asks the real GitHub, and only reads
.venv\Scripts\python.exe tools\lock_requirements.py   # after an update of a package, asks PyPI
```

## Rules

- **Layers.** `ui` calls services in `core`. Only `network` (and `identity_service`,
  `validation` and `application` for keys, constants and versions) imports RNS or LXMF.
  Services and storage never import Qt.
- **Threads.** Services publish events from any thread. The interface receives them through
  `EventBridge` with a queued connection. Never block the Qt thread.
- **Truthful states.** `DELIVERED` is only set after a confirmation by LXMF, `Read` only after a
  receipt of the recipient. Green is only shown if another node was observed, and for a private network
  only after its proof. Never present a guess as a fact.
- **Isolation.** Only `NetworkPolicy.for_profile` decides what is allowed, and only `NetworkConfig.for_profile` turns
  that into connections. A private network has exactly one interface, with an access code. Nothing may fall back
  to another network, profile or transport.
- **Tor.** Outgoing TCP connections are only opened by `network/connector.py`. Never add a way around the policy or
  `network/guard.py`, not even for a test. Only stop the Tor process that this instance has started. "Published" is not
  "reachable", and a running process is not a connection.
- **Updates.** Only `network/update_transport.py` opens connections for them, through `connector.py` and `UpdatePolicy`.
  Nothing decides about a version except the signed metadata, not even the GitHub API. No setting, option or variable may skip a
  verification. `updater/` imports neither Qt, RNS nor `hermit.network`, and never opens a connection.
- **Installing.** Never overwrite or delete a file that `release.json` of an old version does not list with the same hash. Write the
  journal before every step. `Hermit.exe` is replaced last, in one operation. A missing connection is no reason to go back.
- **Signing keys.** Never create, read, move or print the keys of the project, and never commit a `.pem` file. Tests make their
  own keys. Never publish, tag, merge or push without the explicit permission of the owner.
- **Workflows.** Pin actions to a commit. Secrets only in the single step that signs, and never in a workflow for pull
  requests. `tests/unit/test_workflows.py` checks this.
- **Replies** name a message with its LXMF id, or in groups with its random id and the author, never with a number of the
  database. Look it up only in the same conversation. Never ask others for a missing original. A quotation of
  the sender is unverified, and members get no quotation of a message from before they joined.
- **Tor files.** They only come from the Tor Project, with a valid signature and pinned checksums. See
  `docs/BUILDING.md`. Never commit them.
- **Access.** Expiration, uses, revocation and removal are decided by the host in `core/access_service.py`. Do not offer
  them where only the program of the visitor could check them.
- **Secrets.** Invitation links, tokens, onion keys and onion addresses never appear in a log, an exception text or a test
  report.
- **Passwords** of networks are only in `CredentialStore` and in memory. Never write them to a
  configuration file, a log or a message, and never add a default password.
- **Events** follow `docs/HERMIT_PROTOCOL.md`. Check the format in `core/protocol.py` and the right
  of the sender in the service. Send them only to programs that support them.
- **Migrations.** Never change a published step in `storage/migrations.py`. Add a new one.
- **Identity.** Never overwrite, regenerate or log an identity.
- **Remote data is untrusted.** Show it as plain text. Never open links or load anything. An announcement does not prove
  a name, a program or that somebody is online.
- **Checkable buttons** react to `toggled`, not to `clicked`, or they do not work with a screen reader.
- **Widgets need a parent before `setVisible(True)`**, or Qt opens them as separate windows. A
  fixture in `tests/ui/conftest.py` checks this.
- **The start animation comes first.** Nothing that `main.py` imports directly may load RNS. A
  test checks this. Create widgets only on the Qt thread, and only while the picture rests.
- **RNS runs once per process.** Unit and UI tests use `FakeTransport`. Tests of the network
  start separate processes.
- **Do not raise the versions of `rns` or `lxmf`** without checking every point in
  `network/rns_compat.py` and running the network tests.
- **New files in the build** have to be allowed in `tools/release_manifest.json`. Look at them first. A path that a package
  already contains is only accepted for one file with its SHA-256, see "Paths of others" in `docs/BUILDING.md`.
- **The version** is only written in `src/hermit/__init__.py`, and has a section in `CHANGELOG.md`.
- **Colours, sizes and texts** belong in `ui/theme.py`, `dark.qss` and `ui/strings.py`.
- **Tests** never use the real profile. Mocked tests are not evidence that the network works.
- Never commit identities, databases, logs or anything from a profile folder.
- **Deleting.** Scripts and Hermit itself never delete user data, copies of a database or old builds without
  a question. Name the exact path instead.
- Out of scope for 0.3: updates on other systems than Windows, files, calls, propagation nodes, Tor bridges, camera, plugins, telemetry.
