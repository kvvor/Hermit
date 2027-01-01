# Publish a version

`Hermit_Release_Guide_RU.txt` describes the same steps in Russian with every command.

## Who does what

| Step | Who |
|---|---|
| Version number, change log, guides | Developer |
| Tests on Windows and Linux | GitHub, after every push |
| Build from pinned packages, verification of Tor, contents of the archive, start of the unpacked archive, report | GitHub after a tag, or `tools\build_windows.ps1 -Release` |
| Signature | **Developer**, or GitHub if it was set up, after an approval |
| Review of the draft | **Developer** |
| Publication | **Developer** starts the workflow, or uploads the files |
| Existing copies find the version | Hermit, at the next check |

Nothing becomes public without the two steps of the developer. The workflows never merge, tag or push anything.

## Once before the first release

All of it was done on 2026-12-31.

1. Create the keys and publish the empty list, see [SIGNING.md](SIGNING.md).
2. Make the repository public. GitHub does not answer anonymous requests for a private one.
3. Commit `root.json`. Only versions built after that can update themselves.

What is special about the first version with updates, `0.3.1-alpha.1`:

- No published version can update to it, because 0.3.0 has no updates. Step 10 is therefore only possible with the version after
  it. Until then, nobody has shown that an update from GitHub works.
- The workflow *Build for Windows* passed on 2027-01-01, after a correction, see
  [TESTING.md](TESTING.md#correction-after-the-first-build-on-github). *Release* uses the same build, but has never run itself. If
  something else than documents has changed since then, repeat the build by hand before you push the tag:
  `gh workflow run build-windows.yml --ref main`. It publishes nothing.
- The signature in `timestamp.json` ends on 2027-03-01. Signing a version renews it. Otherwise renew it before that day.

## Every release

1. Change `__version__` in `src/hermit/__init__.py`. It is the only place. Use `1.2.3`, `1.2.3-rc.1`, `1.2.3-beta.1` or
   `1.2.3-alpha.1`. The number after the last one always has to be higher.
2. Describe it in `CHANGELOG.md` below `## <version> — <date>`. This part becomes the release notes in Hermit and on GitHub.
3. If the updater needs something new, raise `UPDATER_VERSION`. If older updaters cannot install this version,
   raise `NEEDS_UPDATER` as well. Older copies then ask their users to unpack the version by hand.
4. Run the tests in [TESTING.md](TESTING.md), including the ones that GitHub cannot run: Tor and the packaged program.
5. `powershell -ExecutionPolicy Bypass -File tools\build_windows.ps1 -Release` and read `releases\v<version>\RELEASE_REPORT.txt`.
6. Merge into `main`, then create and push the tag `v<version>`.
7. The workflow *Release* checks the tag, runs the tests and builds the archive again.
   - With signing on GitHub: approve the environment `release-signing`. The workflow prepares a signed draft.
   - Without it: give `releases\v<version>` another name if step 5 has created it, because the archive of GitHub gets the same one. Then
     `gh run download <run> --name unsigned-release --dir releases`, sign, and create the draft yourself:

     ```powershell
     $v = "v0.3.1-alpha.1"
     gh release download update-metadata --dir releases\update-metadata --clobber
     .venv\Scripts\python.exe tools\sign_release.py sign releases\$v
     gh release create $v --draft --verify-tag --prerelease --latest=false --title "Hermit $v" --notes-file releases\$v\RELEASE_NOTES.md `
       (Get-ChildItem releases\$v, releases\update-metadata).FullName
     ```
8. Look at the draft: name, notes, and all files.
9. Start the workflow *Release* by hand with the tag. It verifies the draft like an existing Hermit, publishes it, and then
   replaces the files of `update-metadata`, with `timestamp.json` as the last one. GitHub creates the environment
   `release-publishing` at the first run. Add yourself as a *required reviewer* there if you want to confirm every publication.
10. Start an older copy of Hermit, at least 0.3.1-alpha.1, and install the update. This is test K in [TESTING.md](TESTING.md).

Files of a published version never change. A mistake always leads to a new number.

## Recover from a broken release

| Situation | What to do |
|---|---|
| The draft is wrong | Delete the draft, not the tag of a published version. Correct, use a new number |
| Published, but not yet in `update-metadata` | Nobody is offered the version. Do not upload the list |
| Some people have already installed it | `gh release download update-metadata --dir releases\update-metadata --clobber`, `tools\sign_release.py withdraw <version>`, upload the list. Then publish a corrected version with a higher number |
| It does not start | Copies of Hermit go back by themselves. Withdraw it all the same |
| The release key was stolen | `tools\update_keys.py replace release`, upload the list, then `withdraw` unknown versions |

A withdrawn version is not removed from computers that have it. Copies never go back to a lower number by themselves.

## Workflows

| File | Runs | Rights |
|---|---|---|
| `tests.yml` | Every push and pull request | Read |
| `build-windows.yml` | Every pull request, by hand, and for a release | Read |
| `release.yml` | Tags `v*`, and by hand to publish | Read. `sign` sees the key, `draft` and `publish` may write releases |
| `renew-metadata.yml` | Twice a month, if switched on | Writes one release, sees only the timestamp key |

Actions of others are pinned to a commit. Python packages are pinned with their SHA-256 in `requirements-lock.txt`, made by
`tools\lock_requirements.py`.
