# Security

Hermit 0.3.1-alpha.1 is experimental. Neither Hermit nor its use of Reticulum, LXMF and Tor has been
independently audited. Do not use it where a failure could put somebody in danger.

## What is protected

- **Messages in transit** are end-to-end encrypted by Reticulum. Hermit contains no
  cryptography of its own and does not weaken any check of RNS or LXMF.
- **Senders are verified.** A message is only shown if its LXMF signature is valid. If the key
  of the sender is not known yet, the message is held back. Invalid messages are discarded.
- **The private key** is encrypted with Windows DPAPI for the current Windows user. On other
  systems it is stored in a file that only the user can read.
- **The identity is never replaced silently.** If the file is damaged, missing or belongs to
  another profile, Hermit stops and explains what to do.
- **No hidden connections.** There is no telemetry. Hermit asks GitHub for new versions only after you have seen a
  notice about it, and you can switch that off. GitHub sees the IP address and the time, but gets no
  information about you, your networks or your version. The list of public nodes is part
  of the program and contacts nobody until you apply a choice or test it. By default Hermit only uses the
  local network. Links in messages are plain text.
- **Private networks** drop every packet without a valid access code of Reticulum (IFAC). Each network has
  a separate identity and database. Hermit never replaces a private network by another one.
- **Network passwords**, the keys of onion addresses and stored invitation links are encrypted with DPAPI. They
  are not in configuration files, logs or messages.
- **Networks for invited people** check every connection before Reticulum sees it. The host decides about
  expiration, uses, approval, revocation and removal, so a changed program of a visitor cannot avoid
  that. See [INVITATIONS.md](docs/INVITATIONS.md).
- **Networks through Tor** never use a direct connection, local discovery or the name servers of the system. A guard
  refuses every other connection of the process. See [TOR.md](docs/TOR.md#kill-switch).
- **The Tor program** is the unchanged one of the Tor Project. Its signature is checked before a build and its
  SHA-256 before every start. Its control port needs a secret file, and only exists on this computer.
- **Updates** are only installed if the developer has signed them with a key that GitHub does not need to know. The
  update process verifies them again by itself, and never offers an older version. With Tor, updates never use
  a direct connection. See [UPDATE_SECURITY.md](docs/UPDATE_SECURITY.md).
- **Replies** only find originals in the same conversation. A quotation that this device cannot compare with the
  original is marked as unverified.
- **Events** such as receipts and group changes only count if the signed sender is entitled to them.

## What is not protected

- **The message history, contacts and settings are not encrypted.** Everybody who can read
  your user profile can read them. Use full disk encryption such as BitLocker.
- **Malware running as your user** can read everything, including the private key.
- **LXMF ratchet keys** are stored by the LXMF library without additional protection in the
  `lxmf` folder of the profile.
- **Everybody with the network password is inside.** This is true for local networks, and for hosted networks
  with the option "Everybody who knows the password". An invitation to them contains the password. Somebody
  can only be excluded with a new password.
- **An invitation is a secret.** Whoever gets the link can use it or ask for access. Prefer approval by the host.
- **While Hermit runs**, the network password and the private key are in the memory of the process.
- **Groups have no key of their own**, and removing a member only takes effect when the others have learned
  of it. Members can keep, pass on or fake what they show to others. See
  [GROUP_MESSAGING.md](docs/GROUP_MESSAGING.md).
- **Privacy settings filter on your computer.** They do not prevent others from sending something, and a
  blocked person can use a new identity.
- **A read receipt is a statement of the other program**, not a proof.
- **Hermit does not promise anonymity.** Without Tor, a TCP endpoint sees your IP address, and devices on the
  local network can see that you use Reticulum. With Tor, your provider still sees that you use Tor, the host
  sees when you are connected, and somebody who watches both ends may connect them. Announcements contain your
  address, and your name if you allow it. With automatic announcements off, Reticulum still answers searches for
  your address.
- **The kill switch protects this process, not the computer.** It works for Python code, which is all code in
  Hermit that uses the network. Other programs, and malware, are not affected.
- **Whoever has the release key can publish an update.** The first download and Windows do not check
  this signature: `Hermit.exe` has no Authenticode signature.
- **An announcement is not a proof** of a name, of a program, or that somebody is online.
- **Display names are not verified.** Anybody can choose any name. Compare the address with
  the other person over a channel that you trust.
- **"Delivered" is confirmed by the recipient's network stack**, before the application
  processes the message. It does not mean that the message was displayed or read. An ignored
  sender may also see "Delivered".
- **Quotations leave your device.** The beginning of a message that you answer is sent to the same person or
  group again. Others can keep it after you have deleted the original.
- **Deleted messages** may be recoverable from the disk. After an update from version 0.1 they are also in
  the copies `database\*.bak`, which you have to delete yourself.
- With `--data-dir`, the folder inherits the access rights of its parent folder. Choose a
  location that other users cannot read.

## Backups

A backup of the identity file can only be restored for the same Windows user on the same
computer, because DPAPI binds it to that account. Never share the identity file and never add
it to Git. The same is true for `database\profiles.db` with the network passwords and
the key of an onion address. If you own a group, do not
restore an old database: the members would ignore your changes.

## Logs

Log files never contain message texts, passwords, keys, invitation links, onion addresses or clipboard
contents. The network tests check this after every scenario. Addresses and hashes are
shortened to six characters.

## Limits against abuse

Incoming messages are limited to 256 KB. At most 200 open message requests and 200 unverified
messages are stored. Unverified messages are deleted after 30 days. At most 50 open invitations and 200 group
messages with an unknown membership are kept. A host checks at most 32 visitors at the same time and keeps 100
open requests. Discovery remembers 1000 users by default.

## Report a problem

The project has no public contact address yet. Report problems directly to the project owner,
and do not publish details before a fix is available.
