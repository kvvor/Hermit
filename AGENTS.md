# Notes for developers and coding agents

Read `docs/ARCHITECTURE.md` first. The rules below protect decisions that are easy to break.

## Commands

```powershell
.venv\Scripts\python.exe -m pytest -n auto
.venv\Scripts\python.exe -m pytest -m "not network"   # without real Reticulum processes
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m ruff format .
powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1
```

## Rules

- **Layers.** `ui` calls services in `core`. Only `network` (and `identity_service`,
  `validation` and `application` for keys, constants and versions) imports RNS or LXMF.
  Services and storage never import Qt.
- **Threads.** Services publish events from any thread. The interface receives them through
  `EventBridge` with a queued connection. Never block the Qt thread.
- **Truthful states.** `DELIVERED` is only set after a confirmation by LXMF. Green is only
  shown if another node was observed. Never present a guess as a fact.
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
- Out of scope for 0.1: groups, files, calls, propagation nodes, plugins, telemetry.
