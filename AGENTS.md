# Notes for developers and coding agents

Read `docs/ARCHITECTURE.md` first. The rules below protect decisions that are easy to break.

## Commands

```powershell
.venv\Scripts\python.exe -m pytest -n auto
.venv\Scripts\python.exe -m pytest -m "not network"   # without real Reticulum processes
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format .
powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1
powershell -ExecutionPolicy Bypass -File tools\packaged_test.ps1   # opens windows for two minutes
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
- **Isolation.** Only `NetworkConfig.for_profile` decides about connections. A private network has exactly
  one interface, with an access code. Nothing may fall back to another network or profile.
- **Passwords** of networks are only in `CredentialStore` and in memory. Never write them to a
  configuration file, a log or a message, and never add a default password.
- **Events** follow `docs/HERMIT_PROTOCOL.md`. Check the format in `core/protocol.py` and the right
  of the sender in the service. Send them only to programs that support them.
- **Migrations.** Never change a published step in `storage/migrations.py`. Add a new one.
- **Identity.** Never overwrite, regenerate or log an identity.
- **Remote data is untrusted.** Show it as plain text. Never open links or load anything.
- **Widgets need a parent before `setVisible(True)`**, or Qt opens them as separate windows. A
  fixture in `tests/ui/conftest.py` checks this.
- **The start animation comes first.** Nothing that `main.py` imports directly may load RNS. A
  test checks this. Create widgets only on the Qt thread, and only while the picture rests.
- **RNS runs once per process.** Unit and UI tests use `FakeTransport`. Tests of the network
  start separate processes.
- **Do not raise the versions of `rns` or `lxmf`** without checking every point in
  `network/rns_compat.py` and running the network tests.
- **Colours, sizes and texts** belong in `ui/theme.py`, `dark.qss` and `ui/strings.py`.
- **Tests** never use the real profile. Mocked tests are not evidence that the network works.
- Never commit identities, databases, logs or anything from a profile folder.
- **Deleting.** Scripts and Hermit itself never delete user data, copies of a database or old builds without
  a question. Name the exact path instead.
- Out of scope for 0.2: files, calls, propagation nodes, plugins, telemetry.
