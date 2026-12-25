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

The network tests need four addresses with a proof of work. They are computed on the first
run, which takes a few minutes, and kept in `.pytest_cache`. No test contacts a public node. After every
scenario the logs of all nodes are searched for network passwords and message texts.

## The packaged program

```powershell
powershell -ExecutionPolicy Bypass -File tools\packaged_test.ps1 `
    -PreviousBuild dist\Hermit-0.1.0-alpha.1\Hermit.exe
```

Two copies of `Hermit.exe` are controlled through their real buttons and fields: update of a profile of
version 0.1, creating and joining a private network, contact, group, delivery, read receipt, appearance,
restart, change of the network. All connections stay on this computer. It takes about two minutes. Do
not use the keyboard meanwhile, because read receipts need an active window. The script deletes nothing and
prints the folder with its temporary data.

## Two users on one computer

1. Start two users in PowerShell, in the project folder:

   ```powershell
   .\dist\Hermit\Hermit.exe --data-dir $env:TEMP\hermit-alice
   .\dist\Hermit\Hermit.exe --data-dir $env:TEMP\hermit-bob
   ```

2. In both windows choose a name, select **Create Identity**, then **Continue**.
3. Alice: **Settings → Network → Create Network**. Enter a name, select **Generate password** and **Host Private
   TCP Network**, choose the listen address `127.0.0.1`, switch **Enable hosting** on, and select **Create
   network**. Copy the details and the password, then **Restart and switch**.
4. Bob: **Settings → Network → Join Network**. Enter the values, with the host `127.0.0.1`. Select **Connect**.
5. Bob must show "Private network connected".
6. Bob: **Settings → Profile → Copy address**. Alice: **New conversation → New contact**.
7. Send a message. After the creation of a network it can stay at "Searching for recipient" for one to three
   minutes, until Bob's address is prepared. This happens once.

## Tests with two computers

Prepare both computers with the same version. Use invented names. Record the date, the versions
and PASSED or FAILED for each test. A Russian version for the project owner is
`Hermit_Test_Guide.txt`.

### Test A: public messages on the local network

1. Connect both computers to the same network. Turn VPN programs off.
2. Start Hermit on both. Allow it in the firewall question. If Windows treats the network as
   *public*, change it to *private*, or also allow public networks for Hermit.
3. The status shows "Local network active" and, after some seconds, "1 node nearby".
4. Exchange addresses, add each other and send messages in both directions.

Expected: "Delivered" on the sending side and the same text on the other side.

### Test B: private network

| Step | Expected |
|---|---|
| B1. Create a Private Local Network on one computer, join on the other | "Private network connected" on both |
| B2. Host a private TCP network with the address of the local network | The same, and messages in both directions |
| B3. Join with a wrong password | "private network not verified", no message arrives |
| B4. Close Hermit on the host | The other side shows no connection and stays in the private network |
| B5. Start the host again | Connected again without a restart |
| B6. Repeat B2 with two different Internet connections and a common VPN | As B2 |

### Test C: read receipts

1. Switch **Send read receipts** on at Bob's side. Bob opens another conversation, or minimises the window.
2. Alice writes. Expected: "Delivered", not "Read".
3. Bob opens the conversation. Expected: "Read" after some seconds.
4. Bob switches the option off. Repeat 2 and 3. Expected: it stays "Delivered".

### Test D: groups, better with three computers

1. Alice creates a group with Bob and Charlie. Both accept.
2. Everybody writes. Expected: "Delivered 2/2" and the right names.
3. Close Hermit at Charlie's side. Write. Expected: "Delivered 1/2", and Charlie is named under **Info**.
4. Start Charlie again, select **Retry** under **Info**. Expected: "Delivered 2/2", and Bob does not see the
   message twice.
5. Remove Charlie. Bob writes. Expected: "Delivered 1/1", and Charlie gets nothing.

### Test E: profiles

Switch between the public and the private network. Expected: different addresses, and every contact, message and
group only in its own network.

### Test F: Internet through a public node

1. Choose the same node on both computers, **Apply settings**, and restart.
2. Select **Announce now** on both, then write in both directions.
3. Restart Bob without an announcement. Alice writes first. Expected: probably "Delivery failed", see
   [PRIVACY.md](PRIVACY.md). Then Bob writes first. Expected: delivered, and Alice can answer.

### Test G: failures

| Step | Expected |
|---|---|
| Send to a computer that is turned off | "Delivery failed" after some time, never "Delivered" |
| Start the other computer, then select Retry | "Delivered", and the message appears once |
| Interrupt the network while sending | "Delivery failed" or "Delivery status unknown" |
| Enter a wrong TCP port | "TCP disconnected" with a reason, the window stays usable |
| Restore the network | The status recovers without a restart |

### Test H: interoperability

Repeat test A with Sideband or MeshChatX on one side. Text must arrive in both directions, both sides must show
the delivery, and the other program must show nothing about receipts or groups.

## Results for 0.2.0-alpha.1

Tested on 2026-12-25 with Windows 11 (build 26300), Python 3.12.10, RNS 1.6.2, LXMF 1.3.2 and
PySide6 6.12.1, on **one** computer.

| Test | Result |
|---|---|
| Unit and interface tests (659) | PASSED |
| Network tests with real RNS and LXMF over loopback TCP (26), including the scenarios below | PASSED |
| Public messages, delivery and requests | PASSED |
| Private network of three members, a fourth with a wrong password gets nothing in | PASSED |
| Private member never connects to a public node, also if the host fails | PASSED |
| Read receipts: only after the message is visible, none if switched off, none to other LXMF programs | PASSED |
| Group of three: states per recipient, restart, removal, offline member | PASSED |
| Profiles: different identities, separate messages, contacts and waiting deliveries | PASSED |
| No password and no message text in any log of these scenarios | PASSED |
| Private local network: protected interface, no other connection | PASSED with one instance |
| `Hermit.exe`: smoke test of the build script | PASSED |
| `Hermit.exe`: scenario of `packaged_test.ps1`, including the update of a profile that version 0.1 has used | PASSED |
| Layout of windows and dialogs at 100, 125 and 150 % | Pictures and automatic check PASSED, on a real screen only 100 % |
| Tests A to E with two computers | NOT RUN, only one computer was available |
| Private local network between two computers | NOT RUN. Two instances on one computer cannot share the ports |
| Test F: public nodes | NOT RUN. No public node was contacted during this version. On 2026-12-24 rmap.world:4242 accepted a TCP connection |
| Router, port forwarding, CGNAT, VPN | NOT RUN |
| Test H: Sideband, MeshChatX | NOT RUN. A plain LXMF program was tested automatically |
| Linux, and the GitHub workflow | NOT RUN |

Two findings of these tests:

- A public transport node does not find somebody who has not announced the address since the last connection.
  Hermit explains this and shows a hint, see [PRIVACY.md](PRIVACY.md).
- A new identity can only be reached when its proof of work is finished, after one to three minutes. Waiting
  invitations and messages then arrive at once.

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
