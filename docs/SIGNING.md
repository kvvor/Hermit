# Signing keys

Existing copies of Hermit only accept versions that are signed with the keys described here. **The keys have to be
created by the owner of the project, on their own computer.** They are not part of the source code, and nobody
else can create them later. How they protect an update is explained in [UPDATE_SECURITY.md](UPDATE_SECURITY.md).

**State:** the owner has created the keys on 2026-12-31. `src/hermit/resources/update/root.json` is in Git since commit `8211d60`, and
the empty signed list is published as the release `update-metadata`. Do not create them again: all copies with the present
`root.json` would be cut off. Builds from before that commit say "This build cannot update itself". The release tool refuses a build
without exactly this `root.json`, and `sign_release.py` refuses to sign an archive that does not trust the keys.

These keys have nothing to do with identities of Hermit, onion services, GitHub or Windows.

## Create the keys, once

```powershell
.venv\Scripts\python.exe tools\update_keys.py create
```

The command asks for two different passphrases with at least 12 characters, and shows nothing of them. It creates:

| File | Use | Where to keep it |
|---|---|---|
| `%USERPROFILE%\Hermit-Signing-Keys\root.pem` | Changes the trusted keys. Needed about every two years | On an offline medium. Delete it from the computer after a check of the copy |
| `…\root-backup.pem` | The same, if the first one is lost | On another medium at another place |
| `…\release.pem` | Signs versions | On the computer that signs, or encrypted as a secret of GitHub |
| `…\timestamp.pem` | Confirms that nothing newer exists | The same |
| `releases\update-metadata\` | The signed list, still without a version | Published as the release `update-metadata` |
| `src\hermit\resources\update\root.json` | The public keys, for every build | In Git. It contains nothing secret |

All `.pem` files are encrypted. Keep the passphrases apart from the files, for example in a password manager.
Whoever loses both root keys can never change the keys again: all users would have to install a new version by hand.
The commands never replace a key file, and refuse a folder inside of the project.

Then publish the empty list, so that copies of Hermit find it, and commit the public keys:

```powershell
gh release create update-metadata --prerelease --latest=false --title "Signed list of versions" `
  --notes "Used by Hermit to find updates. Do not delete or change this release." (Get-ChildItem releases\update-metadata).FullName
git add src/hermit/resources/update/root.json
git commit -m "feat(security): trust the release keys of Hermit"
```

Both is done for this repository. Do not switch on *immutable releases* in its settings, because the files of
`update-metadata` have to change.

The repository has to be **public**. Hermit asks GitHub without an account, and a token inside of the program would be public
as well. If the source code shall stay private, publish the releases in a separate public repository, and enter it as `repository` in
`src/hermit/resources/update/source.json`, and in `OFFICIAL_SOURCE` of `tools/release.py`. The workflows can only write to their own repository, so upload the files there by hand.

## Sign a version

```powershell
.venv\Scripts\python.exe tools\sign_release.py sign releases\v0.3.1-alpha.1
```

The command compares the archive with `SHA256SUMS`, verifies the present list with the key in the source code, adds
the version with its size, SHA-256 and notes, creates `SHA256SUMS.sig`, and finally reads the result like an existing Hermit.
It uploads nothing. Before, get the present list if another computer or the workflow has changed it:

```powershell
gh release download update-metadata --dir releases\update-metadata --clobber
```

`tools\sign_release.py check releases\v<version>` repeats the verification without a key.

## Renew the signatures

| What | Before it ends after | Command |
|---|---|---|
| `timestamp.json` | 60 days | `tools\sign_release.py renew`, or the workflow *Renew the list of versions* |
| `targets.json`, `snapshot.json` | 400 days | Happens with every new version, otherwise `tools\update_keys.py renew` |
| `root.json` | 730 days | `tools\update_keys.py renew` with the root key |

`tools\update_keys.py show` lists the dates. Every new version renews the timestamp as well. If it has expired, nobody loses
anything, but Hermit cannot find updates until the new file is uploaded.

## Replace a key

```powershell
gh release download update-metadata --dir releases\update-metadata --clobber
.venv\Scripts\python.exe tools\update_keys.py replace release      # or timestamp, or root
gh release upload update-metadata (Get-ChildItem releases\update-metadata -Exclude timestamp.json).FullName --clobber
gh release upload update-metadata releases\update-metadata\timestamp.json --clobber
```

The new file is called `release-2.pem`. The command needs the root key once. Existing copies of Hermit follow the
chain from their own `root.json` to the newest one, so they accept the new key without an update. From
then on, they refuse the old one. Use the new file with `--key`, and replace the secret on GitHub. If
the release key was stolen, also look at the list with `update_keys.py show`, and `withdraw` versions that you do not know.

If `root.pem` is lost, `replace root` uses `root-backup.pem` and creates a new key instead of the lost one.

Newer builds may contain a newer `root.json`: copy the one with the highest number from `releases\update-metadata`.
Never remove the older files there. Old copies need all of them.

## Signing on GitHub

By default, the workflow only builds, and you sign on your computer. If the workflow shall sign:

1. **Settings**, **Environments**: create `release-signing`, `release-publishing` and `release-timestamp`. Add yourself as a
   *required reviewer* of the first two, and limit `release-signing` to tags `v*`. If your plan does not offer reviewers for
   this repository, sign on your computer instead.
2. Secrets of `release-signing`: `HERMIT_RELEASE_KEY` with the content of `release.pem`, and `HERMIT_RELEASE_PASSPHRASE`.
3. Secrets of `release-timestamp`: `HERMIT_TIMESTAMP_KEY` with the content of `timestamp.pem`, and `HERMIT_TIMESTAMP_PASSPHRASE`.
4. **Variables** of the repository: `SIGN_ON_GITHUB` = `true`, and `RENEW_ON_GITHUB` = `true`.

GitHub switches scheduled workflows off if a public repository had no activity for 60 days. So look at the dates with
`tools\update_keys.py show` from time to time.

Never enter a root key on GitHub. The secrets are only visible for the single step that signs. That job has no right to publish, and
the job that publishes sees no key. Pull requests never reach them.

This is a compromise: whoever controls your GitHub account can then sign versions. With signing on your own computer they cannot.

## Check a release without Hermit

```powershell
Get-FileHash .\Hermit-v0.3.1-alpha.1-Windows-x64.zip      # compare with SHA256SUMS
.venv\Scripts\python.exe tools\sign_release.py check releases\v0.3.1-alpha.1
```

`SHA256SUMS.sig` is an Ed25519 signature of the file `SHA256SUMS` in Base64. The public key is the one for `targets` in `root.json`.

## Tests

Tests create their own keys in temporary folders. They are worth nothing outside of the test, and `tools\release.py`
refuses to publish a build that uses another server.
