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
2. PyInstaller creates `dist\Hermit`. An earlier build is renamed, not deleted. `tools\hermit.spec` reduces `PATH` to
   Windows itself, so no library of another program on this computer gets into the build.
3. Tor, the licences and the guides are copied beside `Hermit.exe`.
4. `tools\release.py check` compares every file with `tools\release_manifest.json`.
5. `tools\smoke_test.py` starts the program three times with temporary profiles.
6. With `-Release`: `releases\Hermit-v<version>-Windows-x64.zip`, a check of the finished archive, and a
   file with its SHA-256. An archive with the same name is renamed first.

Then test the result like two users:

```powershell
powershell -ExecutionPolicy Bypass -File tools\packaged_test.ps1
powershell -ExecutionPolicy Bypass -File tools\packaged_tor_test.ps1   # uses the real Tor network
```

## What the release check does

A file that no rule in the manifest allows stops the release, so nothing gets in unnoticed. In addition:

- the Tor files must have the pinned SHA-256,
- names of private files (identities, databases, logs, credentials, keys, cookies, Tor data) are refused,
- independently of its name, no file may be a database, contain a private key, or contain the paths or the user
  name of the developer.

Rules name exact places. Files such as `sqlite3.dll` or licences are therefore not rejected because of their names.
After an update of a library, new files may have to be added to the manifest. Look at them first.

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
  `Get-FileHash .\Hermit-v0.3.0-alpha.1-Windows-x64.zip`
- The program is **not signed**. Windows SmartScreen warns, and a virus scanner may react to `tor.exe`.
- Never pass on your folder `%LOCALAPPDATA%\Hermit`. It contains your identity and your messages.
- Hermit has no licence yet, and the Reticulum License restricts the field of use. Read
  `THIRD_PARTY_NOTICES.txt` before you publish anything.
- Hermit uses strong cryptography. Some countries have rules about that and about Tor.
