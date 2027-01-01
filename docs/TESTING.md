# Testing

## Automated tests

```powershell
.venv\Scripts\python.exe -m pytest -n auto            # everything
.venv\Scripts\python.exe -m pytest -m "not network"   # unit and interface tests
.venv\Scripts\python.exe -m pytest -m network         # real Reticulum processes
.venv\Scripts\python.exe -m pytest -m tor -n 3        # real Reticulum processes and the real Tor network
```

| Suite | What it uses |
|---|---|
| `tests/unit` | Real services and SQLite, fake network |
| `tests/ui` | The complete window with real services, fake network, no visible windows |
| `tests/integration` | Separate processes with **real** RNS and LXMF, connected through a real transport node over TCP on the loopback interface. Nothing is mocked |
| `tests/integration/test_tor_network.py` | The same through the **real Tor network**. Needs the Internet and `tools/fetch_tor.py`. Only runs with `-m tor` |

The first two suites prove nothing about real networks. The third one does not replace the
tests with two computers below, because it uses neither a real network nor a firewall.

The network tests need four addresses with a proof of work. They are computed on the first
run, which takes a few minutes, and kept in `.pytest_cache`. No test contacts a public node. After every
scenario the logs of all nodes are searched for network passwords, invitations, onion addresses and message texts.

Hermit is made for Windows, but the tests also run on Linux, to find out what depends on the system by accident. There is no
DPAPI, so `tests/protection.py` replaces it, with a key that all processes of one test run share. A program that a
test starts has to call `protection.install()` to read private networks. Hermit itself contains no such replacement.

The Tor tests only connect Hermit to itself, with two exceptions: one test asks for a connection to
`www.torproject.org:443` through Tor and closes it again, to check name lookup and exits, and asks GitHub for the releases of
Hermit like the update service does. The public list of Tor relays is kept in `.pytest_cache`, because every new profile would download
it again. The first run, and `packaged_tor_test.ps1`, begin without it. During the tests the
connection tables of Windows are read, to see that Hermit has no connection outside of this computer. The
unit tests of the Tor process use a small replacement for `tor.exe`, and prove nothing about the real one.

## The packaged program

```powershell
powershell -ExecutionPolicy Bypass -File tools\packaged_test.ps1 `
    -PreviousBuild dist\Hermit-0.2.0-alpha.1-<time>\Hermit.exe
powershell -ExecutionPolicy Bypass -File tools\packaged_tor_test.ps1
```

Two copies of `Hermit.exe` are controlled through their real buttons and fields: update of a profile of
version 0.1, creating and joining a private network, contact, group, delivery, read receipt, appearance,
restart, change of the network. All connections stay on this computer. It takes about two minutes. Do
not use the keyboard meanwhile, because read receipts need an active window. The script deletes nothing and
prints the folder with its temporary data.

The second script does the same through the real Tor network: onion network, invitation, QR code read from the screen,
approval, Discovery, messages, a killed Tor process, and a restart. It takes two to five minutes.

`-Patience 3` gives both scripts three times as long for every step, for a slow computer or a slow Tor connection.
`-WithoutFocus` (first script) and `-WithLink` (second script) leave out the only checks that need a visible screen: the
read receipt, and the QR code. The scripts then print these checks as `NOT RUN`.

## Updates

No test creates a release on GitHub, and only one needs the published list. A small HTTPS server on this computer answers like GitHub, with
the same pages, redirects, ETags and partial downloads. Every test makes its own signing keys.

| Test | What is real | What is replaced |
|---|---|---|
| `tests/unit/test_update_*.py`, `test_updater_program.py`, `test_signing_tools.py` | python-tuf, TLS, HTTP, files, and in some of them the processes of the helper | GitHub, and tiny archives instead of Hermit |
| `tests/ui/test_update_interface.py` | The windows | The update service |
| `tools/packaged_update_test.ps1` | `Hermit.exe`, `HermitUpdater.exe`, complete archives, a used profile with contacts, a private network and a reply | GitHub. The number of the version and the trusted key are only for this test |
| `tools/packaged_github_test.ps1` | The `Hermit.exe` of the release, its trusted keys, GitHub and the signed list there, Tor | Nothing. But it does not install anything |

```powershell
$env:PYTHONPATH = "tests;tools"
.venv\Scripts\python.exe tests\packaged_update.py build D:\Temp\hermit-update-builds    # about 6 minutes
powershell -ExecutionPolicy Bypass -File tools\packaged_update_test.ps1 D:\Temp\hermit-update-builds
```

The script interrupts a download, installs a version, offers a changed archive, and then a version that converts the database and
does not start. It works in a new folder inside of the given one, and deletes nothing.

`packaged_github_test.ps1` lets the built program look for updates at the real GitHub, in new temporary profiles. It only reads
what every copy of Hermit reads, and needs no key:

```powershell
foreach ($scenario in "Direct", "Automatic", "Tor", "WithoutTor", "Private", "Local") {
    powershell -ExecutionPolicy Bypass -File tools\packaged_github_test.ps1 $scenario
}
```

It compares the stored list with the published one, byte by byte, and reads the connection tables of Windows about 100 times per
second. With Tor, `Hermit.exe` itself must never have a connection to another computer, also while its Tor program is ended
again and again. The scenarios take half a minute to two minutes, and can run at the same time.

Both scripts do not prove that updates from GitHub work. Only a real signed release that an existing copy has
installed can show that. The last step of [RELEASE_PROCESS.md](RELEASE_PROCESS.md) is that test.

## Two users on one computer

1. Start two users in PowerShell, in the project folder:

   ```powershell
   .\dist\Hermit\Hermit.exe --data-dir $env:TEMP\hermit-alice
   .\dist\Hermit\Hermit.exe --data-dir $env:TEMP\hermit-bob
   ```

2. In both windows choose a name, select **Create Identity**, then **Continue**.
3. Alice: **Settings → Network → Create Network**. Enter a name, select **Host Private TCP Network**, choose the listen
   address `127.0.0.1`, switch **Enable hosting** on, and select **Create network**, then **Restart and switch**.
4. Alice: **Settings → Network → Create invitation**, with the address `127.0.0.1`. Copy the link.
5. Bob: **Settings → Network → Join Network**. Paste the link and confirm. Alice selects **Review**, then **Approve**.
   Bob must show "Private TCP Network". With **Host Private Onion Network** the same works through Tor.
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
| B1. Create a Private Local Network on one computer, join on the other | "Private Local Network" on both |
| B2. Host a private TCP network with the address of the local network | The same, and messages in both directions |
| B3. Join with a wrong password | "Connected — private network not verified", no message arrives |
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

### Test I: onion network

The guide in Russian, `Hermit_0.3.0_Test_Guide_RU.txt`, describes these steps for people without previous knowledge.

| Step | Expected |
|---|---|
| I1. Host an onion network, and invite the other computer, in another place with another Internet connection | "Private Onion Network" on both, messages in both directions |
| I2. Import the invitation from a saved picture of the QR code | The same network and fingerprint |
| I3. Turn the Internet off on one side for some minutes | "Connection blocked", messages stay at "Waiting to send". Later they arrive |
| I4. Remove the member | The other side is disconnected at once and cannot return |
| I5. Update a profile that version 0.2 has used | All networks, contacts and messages are there |

### Test J: replies

| Step | Expected |
|---|---|
| J1. Bob answers a message of Alice. Alice clicks on the quotation | Alice sees her own text in the quotation, and Hermit shows the original |
| J2. Scroll far back in the history, and answer an old message | The same |
| J3. Answer in a group of three | Both others see the quotation with the right name |
| J4. Add somebody to the group, and answer a message from before | The new member sees "Original message unavailable", and no text of it |
| J5. Delete the original, and look at the reply | "Original message unavailable" on this device only |
| J6. Answer somebody with version 0.3.0 | A line with `>` above the text |

### Test K: an update from GitHub

Only possible with two published and signed versions, see [RELEASE_PROCESS.md](RELEASE_PROCESS.md). The first one that can update
itself is 0.3.1-alpha.1, so the first possible test is the update from it to the next version.

| Step | Expected |
|---|---|
| K1. Start the previous version, answer the notice, select **Check for updates** | The new version with its notes |
| K2. Interrupt the Internet during the download | It continues by itself |
| K3. **Restart and update** | The new version, with all contacts, messages and networks |
| K4. The same with a network that uses Tor | The same, and only connections to Tor. The first one can take minutes |

### Test H: interoperability

Repeat test A with Sideband or MeshChatX on one side. Text must arrive in both directions, both sides must show
the delivery, and the other program must show nothing about receipts or groups.

## Results for 0.3.1-alpha.1

Three rounds of tests belong to this version: the development on 2026-12-28, the corrections after the first run on GitHub, and the
release candidate of 2027-01-01. **The last one counts**, see "Release candidate of 2027-01-01" below.

Tested on 2026-12-28 with Windows 11 (build 26300), Python 3.12.10, RNS 1.6.2, LXMF 1.3.2, PySide6 6.12.1, python-tuf 7.0.1 and
Tor 0.4.9.18, on **one** computer. "Local GitHub" means the HTTPS server of the tests on this computer.

| Test | Result |
|---|---|
| Unit tests (1054) and interface tests (317), on Windows | PASSED |
| The same and the network tests, on GitHub and on Linux | See "Corrections after the first run on GitHub" |
| Network tests with real RNS and LXMF over loopback TCP (38) | PASSED |
| – direct replies in both directions, a reply to a reply, a deleted original, restart of both | PASSED |
| – replies in a group of three, a new member, restart of all | PASSED |
| – a reply to a plain LXMF program, and one from it | PASSED |
| – a reply after the TCP connection below an open link was replaced | PASSED |
| Tor tests with real processes and real Tor (6) | PASSED in the last run, see below |
| – a reply that was written while Tor was away arrives later and names the same message | PASSED |
| – request of the update service to the real GitHub through Tor, without another connection | PASSED |
| Packaged programs with a local GitHub: search, interrupted download, verification, installation, restart | PASSED |
| – identity, contacts, networks, messages and replies are the same afterwards | PASSED |
| – a changed archive is refused, and no file of the program changes | PASSED |
| – a version that converts the database and does not start is undone, and the old data are used again | PASSED |
| – only the documented fields are sent to the server | PASSED |
| The program that has updated itself: private network, group, messages, reply, restart (`packaged_test.ps1`) | PASSED |
| `Hermit.exe`: smoke test of the build script, with the unpacked release archive | PASSED |
| `Hermit.exe`: `packaged_test.ps1`, with a profile that versions 0.1 and 0.3.0 have used before | PASSED |
| `Hermit.exe`: `packaged_tor_test.ps1` with real Tor | PASSED |
| Download code with the real GitHub, directly: redirect to the storage server, continuation in the middle of a file | PASSED, with a small file of a public project |
| Release archive: contents, checksums, no private files | PASSED |
| **An update from the real GitHub, with a real signature of the owner** | NOT RUN. The keys did not exist yet. For the present state see below |
| The new workflows for the build, the signature and the release on GitHub | NOT RUN. The rules that they must follow are checked by a test |
| Power failure during an update | NOT RUN. Interrupted updates were simulated at every step |
| Two computers, one of them with version 0.3.0 | NOT RUN, only one computer was available. The text for older versions was tested automatically |
| Read receipts of the packaged program on a visible screen | NOT RUN on this day. See below |
| Sideband, MeshChatX and other LXMF programs | NOT RUN |
| Leak test with a packet capture | NOT RUN. The tables of Windows were checked, as for version 0.3.0 |
| Screen reader, used by a person | NOT RUN |

Findings of these tests:

- **Fixed:** a screen reader would have read the captions in the update dialog twice instead of the version, and could not press the
  button in the sidebar. The buttons **Return to reply** and **New messages** did not exist for it at all.
- **Fixed:** the archive of a version stayed on the disk after it was installed.
- **Fixed:** the state of the kill switch survived from one test to the next. This was the cause of a failed test on GitHub.
- **Fixed:** after Tor had restarted, Hermit took the silence of an old link for the answer that the other program does not
  support replies, and sent them as plain text for twelve hours. The test with the kill switch has found this. The same was possible
  with read receipts in version 0.3.0.
- **Fixed:** on a busy computer, Hermit could report messages as seen before they had been arranged on the screen.
- **Slow Tor:** three earlier runs of the Tor tests failed today, because Tor needed longer than 150 seconds to load the list of
  relays or to find a new onion service. Since then, the tests keep the public list of relays, and all six have passed. Hermit
  shows such a state as "connecting", and messages wait.
- **Load:** some tests of the interface compare times. They failed while proofs of work and other tests ran on the same computer, and
  passed without them.
- **Confirmed:** GitHub allows 60 questions per hour to its API for each IP address. The address of the test computer had used
  all of them, probably because the provider shares it between customers. Hermit then relies on the signed list, which has no
  such limit. Exits of Tor will often have the same problem.

### Corrections after the first run on GitHub

On 2026-12-31, GitHub tested commit `8211d60` (run 53012696383). Windows passed: 1370 unit and interface tests, and 38 network
tests. Ubuntu failed in one interface test, and therefore never started the network tests. The same happened in all earlier runs.
All of it was repeated on this computer in a Linux container with Python 3.12.16, partly with two processors like on GitHub.

| Found by | Cause | Who was affected |
|---|---|---|
| `test_dialogs_open_quickly_during_the_proof_of_work`, on Ubuntu | The test. Its calculation let other threads run on Linux, so there was no difference to measure | Nobody |
| `test_history_is_loaded_in_pages`, on Ubuntu in all runs before 0.3.1 | Hermit. The list was drawn before it was scrolled to its place | Users on every system: another part of the conversation flashed up for a moment |
| Network tests, on Linux | The tests. The replacement for DPAPI was missing in the programs that they start | Nobody |
| Network tests, on Linux | Hermit. The check of the port refused one that had just been closed | Only Linux: a host could not start its network again for about a minute |
| `test_switching_the_network_closes_the_profile_before_the_new_start`, on Linux | Hermit. Copies of the process, made by RNS, kept the lock of the profile | Only Linux: the restart after a change of the network could fail |

For every correction there is a test that fails without it.

| Test after the corrections | Result |
|---|---|
| Windows: unit and interface tests (1379), network tests (38) | PASSED. One more test is only for other systems |
| Windows: Tor tests with real processes and real Tor (6) | PASSED. In a run before, at the same time as the network tests, the group of three failed once. The reason was not recorded |
| Linux container: `pytest -m "not network"`, one after the other on two processors, twice | PASSED (1374). 6 tests need Windows or the files of Tor |
| Linux container: `pytest -m network`, three times | PASSED (37). The test of a local network needs an adapter with IPv6. It has passed separately with one |
| The corrected version on GitHub, commit `e186096`, [run 53027105168](https://github.com/kvvor/Hermit/actions/runs/53027105168) on 2026-12-31 | PASSED, on both systems |
| – Windows, 17 minutes | 1378 unit and interface tests passed, 2 skipped. Network tests 38 of 38 |
| – Ubuntu, 11 minutes | 1374 unit and interface tests passed, 6 skipped. Network tests 38 of 38, for the first time on GitHub |
| – the same commit on `main`, run 53031273843 | PASSED |
| `Hermit.exe` with the corrections | See the next section |

### Release candidate of 2027-01-01

Built from commit `b6dc020` with `tools\build_windows.ps1 -Release`. The automated tests also passed on GitHub with the next commit,
`aaaeba3`, which only changes documents, in [run 53119646035](https://github.com/kvvor/Hermit/actions/runs/53119646035): Windows 1387
passed, 2 skipped, and network tests 39 of 39. Ubuntu 1383 passed, 6 skipped, and network tests 38 of 39, one skipped. "Packaged" means `Hermit.exe` and `HermitUpdater.exe` from `dist\Hermit`, which are byte by byte the files
of the archive.

| Test | Result |
|---|---|
| Unit tests (1064) and interface tests (324), on Windows | PASSED. One more test is only for other systems |
| Network tests with real RNS and LXMF over loopback TCP (39) | PASSED |
| Tor tests with real processes and real Tor (6) | PASSED |
| A build in a fresh clone with packages from `requirements-lock.txt`, as GitHub does it (commit `de79177`) | PASSED. The same program, apart from time stamps and lists of `pip` |
| The unpacked archive in a new folder, without Python and with the `PATH` of Windows only | PASSED. Only libraries of the archive and of Windows are loaded, and one of the virus scanner |
| `packaged_test.ps1`, on the visible screen | PASSED, with the read receipt |
| – with a profile in the format of version 0.1, that the build 0.3.0 has used before | PASSED. The databases were converted, and the identity is the same |
| `packaged_tor_test.ps1`, on the visible screen | PASSED, with the QR code |
| Public network: two packaged programs, announcement, message, delivery, reply, through an own Reticulum node | PASSED |
| – the same once through the public node rmap.world:4242, without a name, only between these two programs | PASSED |
| `packaged_update_test.ps1`: search, interrupted download, installation, data afterwards, changed archive, rollback | PASSED, with a local GitHub and keys of the test |
| `packaged_test.ps1` with the program that has updated itself | PASSED, without the check of the read receipt |
| A host that is silent without closing the connection, through real Tor | PASSED. The Tor program of the host was suspended. The member noticed it after 93 seconds, and was connected again when the host was back |
| Release archive: contents, also inside of both programs, libraries, keys, checksums | PASSED |

**The real list of versions on GitHub.** The release `update-metadata` was only read.

| Test | Result |
|---|---|
| `root.json` in `Hermit.exe`, in `HermitUpdater.exe` and on GitHub is the committed one | PASSED |
| Signatures, hashes, sizes, versions and dates, calculated again with other code than the one of Hermit | PASSED. The list is version 1 and empty |
| A changed, unsigned, wrongly signed, missing or expired file is refused, with copies on this computer | PASSED |
| Packaged, directly: nothing is asked before the answer of the user, then only port 443. The stored list is the published one | PASSED |
| Packaged: automatic check, and the history of an empty list | PASSED |
| Packaged, through Tor: `Hermit.exe` itself has no connection to another computer | PASSED |
| Packaged, kill switch: the Tor program is ended again and again during a check, or is missing | PASSED. Hermit waits, and recovers when Tor is back |
| Packaged, private network: asks only with the permission, and through Tor. Local network: never asks | PASSED |

Found by these tests, and corrected. For each of them there is a test that fails without the correction:

- **The release tools accepted a version without the key of the project.** It could have been signed and published, and would never have
  been able to update itself.
- **The release history said that no list had been received**, although the empty list was verified.
- **Tor was not started again** if it was ended while it was starting. Hermit blamed the configuration. Nothing was sent without Tor.
- **A member did not notice that the host was gone**, if nobody closed the connection. In one run, Bob saw "connected" for more than
  eight minutes, and the test failed. In earlier runs, it had taken between half a minute and three minutes.

What these tests do not show:

| Not tested | |
|---|---|
| **An update from the real GitHub with a real signature** | NOT RUN. It needs two signed versions, and there is none. Until an existing copy has installed the next version, nobody has shown that production updates work |
| The workflow *Build for Windows* | FAILED in its first run, and passed after a correction. See the next section |
| The workflows *Release* and *Renew the list of versions* | NOT RUN on GitHub. They have never been started |
| A start of Tor that always works | In one of five runs of `packaged_tor_test.ps1`, Tor did not build its first circuit for six minutes, while another Tor on the same computer was connected after seven seconds. Hermit showed "blocked", and nothing was sent. The reason is not known. Two other runs failed because of the last correction above, and because other tests with Tor ran at the same time. The two after that passed |
| Two computers, a real firewall, routers | NOT RUN. Everything ran on one computer |
| Power failure during an update | NOT RUN. Interrupted updates are simulated at every step |
| Windows 10, other versions of Windows, a computer without the developer tools | NOT RUN |
| Sideband, MeshChatX and other LXMF programs | NOT RUN |
| Leak test with a packet capture | NOT RUN. The tables of Windows were read about 100 times per second |
| Screen reader, used by a person | NOT RUN |

### Correction after the first build on GitHub

The first run of *Build for Windows*, [run 53122403486](https://github.com/kvvor/Hermit/actions/runs/53122403486) with commit `aaaeba3`,
was stopped by the release check: `_rust.pyd` of `cryptography` "contains a path or the name of the developer".

- **What was found.** `C:\Users\runneradmin`, 170 times, always as the beginning of `C:\Users\runneradmin\.cargo\registry\src\`.
- **Why only there.** The check looks for the home folder of the account that makes the build. On GitHub, this is the same folder
  for everybody, and the developers of `cryptography` compile their package there too. On another computer, nobody looked for it.
- **No leak.** The file is byte by byte the one of the wheel on PyPI, whose SHA-256 is in `requirements-lock.txt`. It contains nothing
  about the developer of Hermit, and nothing of the computer that has built Hermit.
- **Correction.** The manifest names this path for this file with its SHA-256. Nothing else is accepted, see
  [BUILDING.md](BUILDING.md#paths-of-others). Every computer now looks for the folder of GitHub.
- **Also found.** The check missed paths with doubled backslashes, as in JSON, and names with other letters than A to Z. It
  finds both now. The second one showed the same folder of GitHub in `DELVEWHEEL` of `zxing-cpp`, also unchanged from PyPI.

Built again from commit `5e6ab9d`. The source code of the program is the same as before.

| Test | Result |
|---|---|
| The old build, checked with the account name of GitHub, before the correction | FAILED with the same message as on GitHub |
| The same after the correction, with the name of GitHub and with the own one | PASSED |
| The tests of the check with seven deliberate mistakes in it, for example without comparing the SHA-256 | Each mistake is found by at least two tests |
| Unit tests (1085) and interface tests (324), on Windows | PASSED. One more test is only for other systems |
| Network tests with real RNS and LXMF over loopback TCP (39) | PASSED. An earlier run at the same time as `packaged_test.ps1` failed in one test: the window did not react for 0.64 seconds instead of 0.5. Alone, all of them passed |
| All steps of the workflow in a fresh clone, with the account name and a short `TEMP` path as on GitHub | PASSED, up to the start of the unpacked program. It is an imitation, and not GitHub |
| `tools\build_windows.ps1 -Release` in the normal folder | PASSED |
| `packaged_test.ps1` with the new build | PASSED, without the check of the read receipt |
| `packaged_github_test.ps1 Direct` with the new build | PASSED |
| *Build for Windows* on GitHub with the correction, commit `8b4d313`, [run 53125683075](https://github.com/kvvor/Hermit/actions/runs/53125683075) | PASSED, up to the start of the unpacked program |
| – its archive, downloaded and checked here | PASSED. The same files as in the local build, and six empty files of `pip`. It is not signed |
| – `packaged_test.ps1` with the program from this archive | PASSED, without the check of the read receipt |
| Automated tests on GitHub with the same commit, [run 53125683085](https://github.com/kvvor/Hermit/actions/runs/53125683085) | PASSED. Windows 1406, 4 skipped, and network tests 38, one skipped. Ubuntu 1400, 10 skipped, and network tests 38, one skipped |

## Results for 0.3.0-alpha.1

Tested on 2026-12-26 with Windows 11 (build 26300), Python 3.12.10, RNS 1.6.2, LXMF 1.3.2, PySide6 6.12.1 and Tor
0.4.9.18, on **one** computer. "Real Tor" means the public Tor network, reached from this computer.

| Test | Result |
|---|---|
| Unit tests (640) and interface tests (248) | PASSED |
| Network tests with real RNS and LXMF over loopback TCP (34) | PASSED |
| Discovery with real processes: announce, find, write without an address, second announcement, another network | PASSED |
| Invitations over TCP with real processes: approval, expiration, uses, revocation, removal, rotated password | PASSED |
| Tor tests with real processes and real Tor (6) | PASSED |
| – two people in an onion network, messages in both directions | PASSED |
| – group of three, read receipt, a member leaves and returns | PASSED |
| – a new onion address closes old connections and needs a new invitation | PASSED |
| – public mode through Tor with an own Reticulum node, and `www.torproject.org:443` through an exit | PASSED |
| – Tor ends unexpectedly: no connection outside of this computer, messages wait and arrive later | PASSED |
| – Hermit crashes: its Tor process ends | PASSED |
| `Hermit.exe`: smoke test of the build script | PASSED |
| `Hermit.exe`: `packaged_test.ps1`, with a profile that versions 0.1 and 0.2 have used before | PASSED, without the check of read receipts, see below |
| `Hermit.exe`: `packaged_tor_test.ps1` with real Tor | PASSED. In 592 checks Hermit itself had no connection outside of this computer |
| `Hermit.exe`: read a QR code from the real screen | PASSED with an earlier build. This part has not changed since |
| Release archive: contents, checksums, no private files | PASSED |
| Sleep of the computer for 45 minutes during a Tor session (not planned) | Hermit has reconnected by itself, see below |
| Unplug the Internet connection during a Tor session | NOT RUN |
| Two computers, in one or in different places | NOT RUN, only one computer was available |
| Public Reticulum nodes of third parties through Tor | NOT RUN. Nobody was asked for permission |
| Networks that block Tor | NOT RUN. Bridges are not supported |
| Read receipts while the screen is locked | NOT RUN |
| Sideband, MeshChatX and other LXMF programs | NOT RUN. A plain LXMF program was tested automatically |
| Leak test with a packet capture | NOT RUN. The tables of Windows were checked, see below |
| Windows 10, several monitors, scaling on a real screen | NOT RUN |
| Linux, and the GitHub workflow | NOT RUN |

How leaks were tested: during the Tor scenarios the TCP and UDP tables of Windows are read again and again for the process of
Hermit. Any connection or listener that is not on this computer is a failure. In addition, direct connections, name lookups,
listeners and local discovery are tried on purpose inside of a running Hermit, and have to be refused. That shows
what the process has opened. It is no proof about other programs, and no independent audit.

Findings of these tests:

- **Fixed:** after **New address**, members who were connected through the old onion address stayed connected.
- **Fixed:** the sections and filters did not open with a screen reader.
- **Fixed:** PyInstaller had copied libraries of other programs into a trial build.
- After the computer had woken up, the Tor process of a host was too slow to answer several times. Hermit started it
  again, and the network was back after about two minutes with the same address.
- **Fixed:** Tor is silent while it reads its stored network data. On a slow computer this took longer than the 15 seconds
  that Hermit waited, so Hermit ended the process and started it again, for more than five minutes. Hermit now waits up to two
  minutes, and shows no connection after 15 seconds of silence. This was probably also the reason for the slow
  recovery after the computer had woken up.
- **Slow Tor:** in the evening of the test day many connections of Tor stalled, timed out or were refused, also for Tor
  processes without Hermit. Of 60 new ones only 24 were connected after 50 to 55 seconds, whatever their
  settings were. `www.torproject.org` could not be opened directly from this network either. The cause is not known. For users
  this means: the first connection can take from 20 seconds to several minutes.
- **Not adopted:** to let a stalled Tor open its connections again was tried with 18 processes. It did not help: 6 of 9 were
  connected with it, and 6 of 9 without it.
- **Known limit:** when the Tor process of a host was ended by force, the member noticed it at once in two of four runs, and
  after 1.6 and 2.7 minutes in the others. Hermit showed the network as connected until then, and in one run a
  message ended as "Delivery status unknown". Afterwards it connected again by itself. See
  [ONION_SERVICES.md](ONION_SERVICES.md).
- **Slow processor:** at times the processor of the computer ran at a quarter of its speed. Five tests with time limits
  failed then, and passed when they were repeated. One of them had a mistake of its own, which is corrected.
- On a desktop that nobody sees, Windows gives no window the focus in the usual way, and every window believes to be active.
  Read receipts were therefore tested on the visible desktop, with an earlier build. This part has not changed since.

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
