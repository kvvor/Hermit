# Security of updates

An update replaces the program that has access to the identity and the messages. So it is verified as if
GitHub, the connection and the download folder belonged to an attacker.

## What protects an update

Hermit uses [The Update Framework](https://theupdateframework.io) (TUF) with the library
[python-tuf](https://github.com/theupdateframework/python-tuf). It contains no cryptography of its own.

Every build contains the first list of trusted keys, `resources/update/root.json`. Everything else is
verified with it:

| File | Signed with | Says | Valid for |
|---|---|---|---|
| `root.json` | root key, offline | which keys may sign what | 730 days |
| `targets.json` | release key | every version with its size, SHA-256, platform, notes and the necessary helper | 400 days |
| `snapshot.json` | release key | which `targets.json` is the present one | 400 days |
| `timestamp.json` | timestamp or release key | that this is the newest state | 60 days |

| Attack | Result |
|---|---|
| Another archive is uploaded to GitHub, also with a matching `SHA256SUMS` | The SHA-256 in the signed list differs. Refused |
| Somebody controls the account on GitHub or the connection | They cannot sign a list. Refused |
| An old list or an old version is offered again | Hermit remembers the numbers, and never installs an older version |
| New versions are hidden | After at most 60 days, the timestamp expires, and Hermit says that it does not know |
| A newer release is only announced on GitHub, but not signed | It is not offered. The GitHub API never decides anything |
| The release key is stolen | A new key, signed with the root key, replaces it. Existing copies accept that by themselves |
| The timestamp key is stolen | It can only delay the news about a version. It cannot offer one |
| The download is changed on the disk after the verification | The helper verifies again, and then every single file |
| The archive contains `..`, absolute paths, links, reserved names or duplicates | Refused before anything is written |
| The release notes contain HTML, scripts, pictures or links | They are shown as text. Nothing is loaded, opened or executed |
| GitHub redirects to another server | Only the hosts in `source.json` are allowed, always with HTTPS and a valid certificate |

`HermitUpdater.exe` contains its own copy of the trusted list. It believes neither Hermit nor the file with the request: it
only installs a signed and newer version into a folder that already contains a complete Hermit, and passes on
only the options `--data-dir` and `--debug`.

There is no setting, option or environment variable that skips the verification. A build for tests has another
`source.json` or `root.json`, and `tools/release.py` refuses to pack a build with another source.

## What does not protect

- **A computer that somebody else controls.** Whoever can write to the folder of Hermit can replace `Hermit.exe` directly.
- **A developer whose release key is stolen and not replaced.** Until then, the attacker can sign versions.
- **The first download.** It cannot be verified by an old copy. Compare `SHA256SUMS` over another channel. There is no
  signature of Windows (Authenticode), so SmartScreen may warn. The signature in `SHA256SUMS.sig` can be checked with
  the source code, see [SIGNING.md](SIGNING.md#check-a-release-without-hermit).
- **A mistake in a version.** The signature says who has published it, not that it is good. The health check only notices that
  Hermit does not start.
- **Privacy towards GitHub** without Tor: it sees the IP address and the time.

Nobody has reviewed this design independently.

## Files on the computer of a user

| Path | Content | Trust |
|---|---|---|
| `%LOCALAPPDATA%\Hermit\updates\metadata` | Copy of the signed list | Verified again at every use |
| `…\updates\downloads` | Archive, also incomplete | Verified before the hand-over and by the helper |
| `…\updates\helper` | Copy of the helper, and the request | The helper was compared with the installed version before the start |
| `…\updates\releases.json` | Last answer of the GitHub API with its ETag | Only used to see whether a release is complete |

Logs contain versions, states and kinds of errors, but no addresses with signatures of the download servers.
