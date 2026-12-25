# Testing

## Automated tests

```powershell
.venv\Scripts\python.exe -m pytest -n auto            # everything
.venv\Scripts\python.exe -m pytest -m "not network"   # unit and interface tests
.venv\Scripts\python.exe -m pytest -m network         # real Reticulum processes
```

| Suite | What it uses |
|---|---|
| `tests/unit` | Real services and SQLite, fake network |
| `tests/ui` | The complete window with real services, fake network, no visible windows |
| `tests/integration` | Separate processes with **real** RNS and LXMF, connected through a real transport node over TCP on the loopback interface. Nothing is mocked |

The first two suites prove nothing about real networks. The third one does not replace the
tests with two computers below, because it uses neither a real network nor a firewall.

The network tests need two addresses with a proof of work. They are computed on the first
run, which takes a few minutes, and kept in `.pytest_cache`.

## Two users on one computer

This is the easiest way to try Hermit. It needs two PowerShell windows in the project
folder. Two instances on one computer cannot use local discovery together, so they are
connected through a small local transport node, which is only reachable from this computer.

1. Start the transport node and leave the window open:

   ```powershell
   .venv\Scripts\python.exe tests\integration\reticulum_hub.py $env:TEMP\hermit-hub 4242
   ```

2. Start the two users in the other window:

   ```powershell
   .\dist\Hermit\Hermit.exe --data-dir $env:TEMP\hermit-alice
   .\dist\Hermit\Hermit.exe --data-dir $env:TEMP\hermit-bob
   ```

3. In both Hermit windows: choose a name, select **Create Identity**, then **Continue**.
4. In both windows: **Settings → Network**, turn off local network discovery, enable the TCP
   connection, enter host `127.0.0.1` and port `4242`, select **Apply settings**.
5. Close both windows and start them again with the same commands. The status at the bottom
   left must be "TCP connected".
6. In Bob's window, open **Settings → Profile** and copy the address. In Alice's window,
   select **New contact** and add it.
7. Send a message from Alice to Bob. After a first launch it can stay at "Searching for
   recipient" until Bob's address is prepared, usually one to two minutes.
8. Bob sees a message request. Select it, then **Accept**, and answer.

## Tests with two computers

Prepare both computers with the same version. Use the desktop application, or
`tools\network_probe.py` to separate network problems from interface problems. Record the date,
the versions and the result for each test.

### Test A: local network

1. Connect both computers to the same network. Turn VPN programs off.
2. Start Hermit on both. Allow it in the firewall question. If Windows treats the network as
   *public*, change it to *private*, or also allow public networks for Hermit.
3. The status shows "Local network active" and, after some seconds, "1 node nearby".
4. Exchange addresses, add each other and send messages in both directions.

Expected: "Delivered" on the sending side and the same text on the other side.

### Test B: Internet

1. Run a transport node that both computers can reach (see [NETWORKING.md](NETWORKING.md)).
2. Connect the computers to different networks, for example one through a mobile phone.
3. Turn off local discovery, enter the TCP endpoint on both, apply, and restart.
4. Send messages in both directions.

### Test C: restart

1. After test A or B, close Hermit on both computers and start it again.
2. Address, contacts and history must be unchanged.
3. Send another message in both directions.

### Test D: failures

| Step | Expected |
|---|---|
| Send to a computer that is turned off | "Delivery failed" after some time, never "Delivered" |
| Start the other computer, then select Retry | "Delivered", and the message appears once |
| Interrupt the network while sending | "Delivery failed" or "Delivery status unknown" |
| Enter a wrong TCP port | "TCP disconnected" with a reason, the window stays usable |
| Restore the network | The status recovers without a restart |

### Test E: interoperability

Repeat test A with Sideband or MeshChatX on one side. Text must arrive in both directions, and
both sides must show the delivery.

## Results for 0.1.0-alpha.1

Tested on 2026-12-24 and 2026-12-25 with Windows 11 (build 26300), Python 3.12.10, RNS 1.6.2, LXMF 1.3.2 and
PySide6 6.12.1.

| Test | Result |
|---|---|
| Unit and interface tests (266) | PASSED |
| Network tests with real RNS and LXMF over loopback TCP (7) | PASSED |
| Installation from the README in a clean folder | PASSED |
| `Hermit.exe`: smoke test of the build script | PASSED |
| `Hermit.exe`: two windows, from onboarding to messages in both directions, over loopback TCP | PASSED, 5 of 5 runs of the builds after the last corrections, and 1 of 1 with the startup animation |
| `Hermit.exe`: history after a restart, damaged identity, profile in use | PASSED |
| `Hermit.exe`: load without activity | 0.0 to 1.3 % of one CPU core, 119 to 159 MB of memory. A new address uses one core for about a minute, once |
| `Hermit.exe`: startup animation filmed from the screen, 76 pictures per second | PASSED, no flash, empty window or border |
| `Hermit.exe`: skipping with Esc, profile in use, first launch | PASSED |
| Startup animation at 125, 150 and 200 % scaling | Pictures PASSED, on a real screen NOT RUN |
| Startup animation with several monitors | NOT RUN |
| Test A: local network with two computers | NOT RUN, only one computer was available |
| Test B: Internet | NOT RUN |
| Test C: restart, with two computers | NOT RUN (automated on one computer) |
| Test D: failures, with two computers | NOT RUN (partly automated on one computer) |
| Test E: Sideband, MeshChatX | NOT RUN |
| Linux, and the GitHub workflow | NOT RUN |
| Screen reader, used by a person | NOT RUN (names and focus order are tested automatically) |

One observation is not explained. In one run of an earlier build, a received message was stored
but was not found in the window of the recipient within 30 seconds. It did not happen again in
5 complete runs and 12 repetitions of that step. If you see it, restart Hermit, the message
is there, and please keep the log file.
