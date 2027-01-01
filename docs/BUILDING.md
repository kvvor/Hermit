# Build and distribute Hermit

Everything runs on this computer. No script uploads anything.

## Requirements

Windows 10 or 11 with 64 bits, Python 3.12, Git for Windows (its `gpgv` checks the signature of Tor), and the
environment from the [README](../README.md).

## Build

```powershell
powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1 -Release
```

1. `tools\fetch_tor.py` checks the Tor program in `vendor`, and downloads it if it is missing.
2. PyInstaller creates `dist\Hermit` with `Hermit.exe`, `HermitUpdater.exe` and the folder `app-<version>`. An earlier build is
   renamed, not deleted. `tools\hermit.spec` reduces `PATH` to Windows itself, so no library of another program on
   this computer gets into the build. The version comes from `src\hermit\__init__.py`, also in the properties of both programs.
3. Tor, the licences and the guides are copied.
4. `tools\release.py list` writes `app-<version>\release.json`, with the size and SHA-256 of every file. The updater needs it.
5. `tools\release.py check` compares every file with `tools\release_manifest.json`.
6. `tools\smoke_test.py` starts the program three times with temporary profiles.
7. With `-Release`, `tools\release.py pack` creates `releases\v<version>`. A folder with the same name is renamed first:

   | File | Content |
   |---|---|
   | `Hermit-v<version>-Windows-x64.zip` | The program |
   | `SHA256SUMS` | Its checksum |
   | `RELEASE_NOTES.md` | The part of `CHANGELOG.md` for this version |
   | `RELEASE_REPORT.txt` | What was checked, in words. Read it before you publish |

   Finally the archive is unpacked into a new folder below `build`, like the updater does it, and started from there.
   Signing is a separate step, see [SIGNING.md](SIGNING.md) and [RELEASE_PROCESS.md](RELEASE_PROCESS.md).

Then test the result like two users:

```powershell
powershell -ExecutionPolicy Bypass -File tools\packaged_test.ps1
powershell -ExecutionPolicy Bypass -File tools\packaged_tor_test.ps1   # uses the real Tor network
```

The update of a packaged program is tested with versions that are built for it, see [TESTING.md](TESTING.md#updates).

## Packages of Python

`requirements-lock.txt` contains the exact version and the SHA-256 of every package. To build with exactly these:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --require-hashes --only-binary :all: -r requirements-lock.txt
.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
```

After an update of a package, run all tests, and then `tools\lock_requirements.py`. It asks PyPI for the checksums.

## What the release check does

A file that no rule in the manifest allows stops the release, so nothing gets in unnoticed. In addition:

- the Tor files must have the pinned SHA-256,
- names of private files (identities, databases, logs, credentials, keys, cookies, Tor data) are refused,
- independently of its name, no file may be a database, contain a private key, or contain the paths or the user
  name of the developer. The paths are also found in URLs and in JSON. Every computer also looks for the folder of the
  account on GitHub, `C:\Users\runneradmin`, so a build is accepted here and there or nowhere,
- updates have to come from the repository of Hermit, and the trusted keys have to be exactly
  `src\hermit\resources\update\root.json`. Without them, a version could never update itself.

Rules name exact places. Files such as `sqlite3.dll` or licences are therefore not rejected because of their names.
After an update of a library, new files may have to be added to the manifest. Look at them first.

The two programs contain further files in compressed form. The check does not look into these parts.

### Paths of others

Many packages are made on GitHub, and some of their files contain the path of a build there. That says nothing about the
developer of Hermit, but the check cannot know it. `foreign_paths` in the manifest therefore names each of these paths, with the
package, the file and its SHA-256. In exactly this file, exactly this path is ignored. Everything else in it is still searched.

If the check or `test_release.py` stops after the update of a package, or because of a new one:

1. Download its wheel from PyPI, and compare its SHA-256 with `requirements-lock.txt`.
2. Compare the file in the wheel with the one in the build. If they differ, the path comes from this computer. Do not
   publish the build, and install the package again with the commands above.
3. Look at every path in the file. Only if all of them begin with `C:\Users\runneradmin`, enter the version, the SHA-256 and the
   longest common part of the path.

Never enter the path of a person, a part of a name with `*`, or a file that was compiled on this computer.

## Update Tor

The versions are pinned in `src\hermit\resources\tor_bundle.json`. Hermit never downloads Tor on the computer of a user, and
checks the SHA-256 of `tor.exe` before every start.

1. Read the announcement of the new version on https://blog.torproject.org and find the *Tor Expert Bundle* for Windows
   (x86_64) on https://www.torproject.org/download/tor/.
2. Enter in `tor_bundle.json`: `version`, `tor`, `released`, `archive`, both `sources`, and the `sha256` of the archive from
   the list of checksums in the same directory of the server.
3. Leave `signing_key` unchanged. It is the fingerprint of the *Tor Browser Developers*
   (`EF6E 286D DA85 EA2A 4BA7 DE68 4E2C 6E87 9329 8290`). If it has really changed, confirm that on several
   pages of the Tor Project first. If only a subkey has expired, replace `tools\tor\tor-browser-signing-key.asc` with the
   current key, whose primary fingerprint must be the same.
4. Run `python tools\fetch_tor.py`. It checks the SHA-256 and the OpenPGP signature of the archive, and
   then stops at the first file that differs from the old version. Only if it has reported "Signature: valid",
   compute the SHA-256 of the files in the archive, enter them under `files`, and run the script again.
5. Compare the licences in `docs` of the archive with `tools\distribution\THIRD_PARTY_NOTICES.txt`.
6. Run `pytest -m tor`, build, and run `packaged_tor_test.ps1`.

Never skip the signature. The checksum alone comes from the same server as the archive.

## Give Hermit to others

- Give the ZIP archive, and tell the SHA-256 over another channel. The receiver can check it:
  `Get-FileHash .\Hermit-v0.3.1-alpha.1-Windows-x64.zip`
- Hermit checks the signature of updates, but **Windows does not know it**, because there is no Authenticode signature. Windows SmartScreen warns, and a virus scanner may react to `tor.exe`.
- Never pass on your folder `%LOCALAPPDATA%\Hermit`. It contains your identity and your messages.
- Hermit has no licence yet, and the Reticulum License restricts the field of use. Read
  `THIRD_PARTY_NOTICES.txt` before you publish anything.
- Hermit uses strong cryptography. Some countries have rules about that and about Tor.
