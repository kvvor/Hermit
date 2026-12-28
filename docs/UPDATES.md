# Updates

Hermit looks for new versions on GitHub, shows them, and installs them after a confirmation. This page describes how it
works. [UPDATE_SECURITY.md](UPDATE_SECURITY.md) explains what is verified, and
[RELEASE_PROCESS.md](RELEASE_PROCESS.md) how a version is published.

## For users

| Where | What |
|---|---|
| Sidebar, above the connection | A button appears as soon as a new version is known. It stays until the version is installed or skipped |
| **Update available** | Versions, size, channel and release notes. **Update now** downloads, **Remind me later** waits for 24 hours, **Skip this version** hides it until there is a newer one |
| **Settings**, **Updates** | Manual check, automatic checks and downloads, notifications, channel, frequency, history |

Nothing is installed without a click on **Restart and update**.

### Automatic checks

Before the first connection, the sidebar explains what GitHub learns. Automatic checks begin when somebody has
answered that, so Hermit never contacts GitHub without telling the user first. By default they happen every
12 hours. Other intervals are: at every start, 6 hours, 24 hours, 7 days, and only by hand.

The times of the last attempt, the last success and the next check are saved. After a failure, Hermit waits
5 minutes, 15 minutes, 1, 3 and then 6 hours, but never longer than the chosen interval. If GitHub limits the number
of requests, Hermit waits as long as GitHub asks for. A failed check is shown as a failure, and not as "no update".

To switch it off: **Settings**, **Updates**, **Automatically check for updates**. **Check for updates** still works.

### Channels

| Channel | Offers |
|---|---|
| Stable | `1.2.3` |
| Beta | also `1.2.3-rc.1` and `1.2.3-beta.1` |
| Alpha | also `1.2.3-alpha.1` |

A new installation follows the kind of its own version, so this alpha version starts with Alpha. Versions are compared
by the rules of [Semantic Versioning](https://semver.org) with the library `semver`. Hermit never installs an older version, whatever
the channel is. After a change to a calmer channel, it waits until that channel has something newer.

## Which connection is used

An update never has a connection of its own. `UpdatePolicy` in `core/network_policy.py` derives from the active network
what is allowed, and `network/connector.py` is the only place that opens it.

| Active network | Update check and download |
|---|---|
| Public network, direct TCP | Direct connection to GitHub. GitHub sees the IP address |
| Public network with Tor | Only through the Tor process of Hermit, with circuits of its own |
| Private onion network | Not without permission. Then only through Tor |
| Private network over TCP | Not without permission. Then over a direct connection |
| Local network only | Never |

With Tor, the kill switch also applies to updates: host names are resolved by Tor, and `network/guard.py` refuses every
direct connection of the process. If Tor is not ready or ends during a download, the download waits and continues
later. It never changes to a direct connection. Another network takes effect after a restart, as always. A
download that has begun continues there, if that network allows it.

A request contains the address, `Accept`, `User-Agent: Hermit`, and for a continued download the position. It contains no
version, name, address, contact, network, installation number or statistics. GitHub does learn
that somebody uses Hermit and looks for updates.

## What happens during an update

```text
IDLE ─► CHECKING ─► AVAILABLE ─► DOWNLOADING ─► VERIFYING ─► READY          Hermit
                                                               │  Restart and update
        COMPLETED ◄─ HEALTH_CHECK ◄─ INSTALLING ◄─ WAITING ◄─ PREPARING     HermitUpdater.exe
                          │              │            │           │
                          └──► ROLLING_BACK ──► FAILED ◄──────────┘
```

1. **Check.** Hermit gets the signed list of versions from the release `update-metadata`, and verifies it. If there is a
   newer version, it asks the GitHub API whether the archive is completely uploaded.
2. **Download** to `%LOCALAPPDATA%\Hermit\updates\downloads`. An interrupted download continues at the same place. If
   GitHub does not allow that, it starts again.
3. **Verification** of size, signature, SHA-256, version and platform. The list in the dialog only shows what was
   really checked.
4. **Hand-over.** Hermit compares `HermitUpdater.exe` with the list of its own files, copies it to
   `%LOCALAPPDATA%\Hermit\updates\helper` and starts it. The helper trusts nobody: it verifies the package again with
   its own copy of the key, unpacks it to `.hermit-update\staged`, and compares every file.
5. **Installation.** Only now, Hermit closes. The helper waits until no program from the folder is running, keeps the
   old programs in `.hermit-update\previous`, puts the new version beside the old one, and replaces `Hermit.exe` last.
6. **Health check.** The helper starts the new version with a random token. The version has to open the data and create
   its window, and then answers with the token. If it does not within 4 minutes, if it ends, or if it reports a problem, the
   helper restores the old version and starts it. A missing Internet connection or Tor is not a problem.

The helper works without administrator rights, opens no connection, and changes nothing outside of the folder of
Hermit. It needs no Python and no other program.

### The folder of Hermit

```text
Hermit\
  Hermit.exe               the program. It loads everything from the folder of its own version
  HermitUpdater.exe
  app-0.3.1-alpha.1\       libraries, resources, Tor, and release.json with a hash of every file
  README.txt, …
  .hermit-update\          journal.json, updater.log, the programs of the previous version
```

A new version gets its own folder, so no file that the old version needs is ever overwritten. Until `Hermit.exe` is
replaced in one single operation, the old version is complete. The previous version is kept. Older ones are
removed file by file with the help of their `release.json`. Files that do not belong to Hermit, or that somebody has
changed, always stay.

If the folder is not writable, for example below `C:\Program Files`, Hermit says so before the download and does not
ask for administrator rights.

## Your data

Identities, databases, networks, onion keys and settings are in `%LOCALAPPDATA%\Hermit`, or in the folder after `--data-dir`. The
helper never opens that folder, except for its own package and metadata in `updates`. A different data directory is used
again after the restart.

Messages that are still waiting when Hermit closes are shown as not sent afterwards, exactly as after a normal exit, and can be
sent again. The dialog says so before the restart.

If a new version changes the format of a database, it makes a copy first (`hermit.db.v<n>.bak`), as always. If
that version is undone, the old version continues with this copy, keeps the converted database as
`hermit.db.newer-<time>.bak`, and tells the user where it is. No database is deleted or replaced by an empty one.

## If an update was interrupted

`journal.json` is written before every step.

| When the computer was switched off | What happens at the next start of `Hermit.exe` |
|---|---|
| During the check, the download or the unpacking | The old version starts. The download continues |
| While files were replaced | `Hermit.exe` is either the old or the new one, and each finds its own files. The old one undoes the rest and reports it. The new one confirms its start |
| During the health check | The new version confirms that it works |

If `Hermit.exe` does not start at all, start `HermitUpdater.exe` in the same folder. It restores the previous version. If that
does not help either, unpack the archive of a version again into a new folder. The data are used again.

## Problems

| Message | Meaning |
|---|---|
| This build cannot update itself | It contains no key of the developer. See [SIGNING.md](SIGNING.md) |
| GitHub could not be reached | No connection, or GitHub is blocked. Hermit tries again by itself |
| The signed list of versions was not found on GitHub | The release `update-metadata` is missing, or the repository is private |
| The signed list of versions has expired | The developer has not renewed the signature for 60 days. Hermit keeps working |
| Hermit could not verify the authenticity… | The file differs from what the developer has signed. It is not installed |
| Hermit is in a folder that it cannot change | Move the complete folder, for example to `D:\Programs` |
| Another window of this Hermit is open | Two copies with different data directories use the same program folder |
| The new version did not start properly | The previous one is back. Details are in `.hermit-update\updater.log` and `hermit.log` |

## Files in the source code

| File | Task |
|---|---|
| `core/update_service.py` | Times, states and decisions, on the thread `hermit-updates` |
| `core/release_version.py` | Comparison and channels |
| `updates/metadata.py` | The signed list, with python-tuf |
| `updates/github.py`, `updates/download.py` | GitHub API with ETag and pages, download with continuation |
| `updates/package.py`, `updates/installation.py` | Structure of a version, journal, replacement and restoration |
| `updates/handover.py`, `updates/first_start.py` | Start of the helper, and the first start of a version |
| `updater/` | `HermitUpdater.exe` |
| `network/update_transport.py` | HTTPS over connections that the policy allows |
