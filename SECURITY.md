# Security

Hermit 0.1.0-alpha.1 is experimental. Neither Hermit nor its use of Reticulum and LXMF has been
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
- **No hidden connections.** There is no telemetry, no update check and no preconfigured
  endpoint. By default Hermit only uses the local network. Links in messages are plain text.

## What is not protected

- **The message history, contacts and settings are not encrypted.** Everybody who can read
  your user profile can read them. Use full disk encryption such as BitLocker.
- **Malware running as your user** can read everything, including the private key.
- **LXMF ratchet keys** are stored by the LXMF library without additional protection in the
  `lxmf` folder of the profile.
- **Hermit is not an anonymity tool.** Your display name and address are announced to the
  connected network. A TCP endpoint sees your IP address and when you are connected. Devices
  on the local network can see that you use Reticulum.
- **Display names are not verified.** Anybody can choose any name. Compare the address with
  the other person over a channel that you trust.
- **"Delivered" is confirmed by the recipient's network stack**, before the application
  processes the message. It does not mean that the message was displayed or read. An ignored
  sender may also see "Delivered".
- **Deleted messages** may be recoverable from the disk.
- With `--data-dir`, the folder inherits the access rights of its parent folder. Choose a
  location that other users cannot read.

## Backups

A backup of the identity file can only be restored for the same Windows user on the same
computer, because DPAPI binds it to that account. Never share the identity file and never add
it to Git.

## Logs

Log files never contain message texts, keys or clipboard contents. Addresses and hashes are
shortened to six characters.

## Limits against abuse

Incoming messages are limited to 256 KB. At most 200 open message requests and 200 unverified
messages are stored. Unverified messages are deleted after 30 days.

## Report a problem

The project has no public contact address yet. Report problems directly to the project owner,
and do not publish details before a fix is available.
