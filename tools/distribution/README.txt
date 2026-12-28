Hermit 0.3.1-alpha.1 for Windows 10 and 11 (64 bit)
===================================================

EXPERIMENTAL. This is an alpha version for tests with people you know. Nobody
has reviewed its security independently. Do not rely on it if a failure would
put you or others at risk.

Start
  1. Unpack the complete ZIP archive into a new folder.
  2. Start Hermit.exe in the folder "Hermit". Nothing has to be installed.
  3. The program is not signed, so Windows SmartScreen may warn about it.
     Compare the SHA-256 of the archive with the one you were given first.

Move or copy the folder "Hermit" only as a whole. Hermit.exe does not work
without the folder "app-0.3.1-alpha.1". It contains the libraries and Tor.

Updates
  Hermit can look for new versions on GitHub and install them. It explains this
  once before the first connection. See "Settings", "Updates".

  Every version is verified with the key of the developer. During an update,
  Hermit closes for a moment. If the new version does not start, the previous
  one comes back by itself.

  Was the computer switched off during an update? Start Hermit.exe. If it does
  not start, start HermitUpdater.exe in the same folder. It restores the
  previous version. Your messages are stored elsewhere and stay as they are.

Your data
  Identities, contacts and messages are in  %LOCALAPPDATA%\Hermit  and not in
  this folder. A new version of Hermit uses them again. Whoever can read that
  folder can read your messages.

Tor
  Hermit contains the unchanged program tor.exe of the Tor Project. It is only
  started if you choose Tor for a network, and ends together with Hermit. An
  installed Tor Browser is neither needed nor used. Hermit is not a product of
  the Tor Project and is not endorsed by it.

  Tor hides your IP address from the node or host that you connect to. It does
  not make you anonymous towards the people you write to, and your Internet
  provider can see that you use Tor.

Files
  Hermit_0.3.1_User_Guide_RU.txt   how to use this version (Russian)
  HermitUpdater.exe                installs updates, started by Hermit
  CHANGELOG.md                     what is new, and known limitations
  SECURITY.md                      what Hermit protects and what it does not
  THIRD_PARTY_NOTICES.txt          components of other projects
