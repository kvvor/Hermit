# Invitations and members

## Two ways to protect a network

| | Only people whom I let in | Everybody who knows the password |
|---|---|---|
| Available for | Hosted networks (TCP and onion). The default | All private networks. The only way on a local network |
| Invitation | Individual, with expiration, maximum uses and approval | Contains the password of the network |
| Revoke an invitation | Yes, checked by the host | No. Change the password |
| Remove one person | Yes, checked by the host | No. Change the password for everybody |
| Who decides | The host, for every connection | Nobody. Whoever has the password is in |

Hermit does not offer expiration or revocation where it could not enforce it.

## Create an invitation

**Settings → Network → Create invitation**, on the computer of the host.

| Option | Values |
|---|---|
| Expiration | 1 hour, 24 hours (default), 7 days, 30 days, never |
| Maximum uses | 1 (default), 5, 10, 25, unlimited |
| Require host approval | On by default. You see the name and the address, and decide |

You get a link and a QR code. **Treat both like a password**: share them privately, and only with the
person you mean. With approval a stolen link does not suffice, but the thief can still ask.

For a network over TCP, Hermit asks for the address under which others reach your computer.
Everybody with the link can read it.

## Use an invitation

**Settings → Network → Join Network**. Paste the link, import a picture with the QR code, or let Hermit read a
code that is visible on your screen. Hermit does not use a camera.

Hermit shows the network, the transport, the endpoint, the expiration and the **host fingerprint**. That is
the LXMF address of the host. Compare it over another channel, for example by telephone. Until you select
**Join network**, nothing is saved and nothing is connected. A link can neither join a network on its own
nor execute anything.

Every network gets a new identity. If you already have a profile for the network, Hermit uses that one, with its
history.

## What each action does

| Action | Invitation | Existing members | Connection |
|---|---|---|---|
| **Revoke** an invitation | Nobody can use it any more. Open requests with it are declined | Stay | Stays |
| **Remove** a member | Others are not affected | This one is out | Closed at once. The same identity needs a new invitation |
| **Change password** (rotation) | Stay valid | Get the new one at the next connection | All are closed for a moment |
| **New address** (onion) | All stop working | Stay members, but need a new invitation for the address | All are closed |
| **Block** in a conversation | Not affected | Stays a member | Stays. Only messages are discarded |

A removed person still has the messages that they have received, and may know the old network password. It is
useless for them, because the gate lets nobody through who is not a member. If you want to be sure, rotate it.
Nobody can prevent a person from asking with a new identity and another invitation. Use the approval.

Blocked people cannot use an invitation either.

## The link

`hermit://join/` followed by Base64 (URL alphabet, without padding) of:

| Part | Content |
|---|---|
| 1 byte | Version, 1 |
| JSON | `n` network identifier, `l` name, `a` access, `r` transport, `k` public key of the host, `c` created, `h` host, `p` port, `e` expiration, and `i` + `t` (identifier and random token of 128 bits) or `s` (password of the network) |
| 64 bytes | Ed25519 signature of the host over `hermit-invitation-v1:` and everything before |

A link has at most 2048 characters. Every field is checked before anything is shown. The
signature proves that nobody has changed the link since it was made. It does not prove who the host is.
That is what the fingerprint is for.

It never contains private keys, the key of the onion address, or anything of other networks. In networks for
invited people it contains no password. The host stores only a hash of the token, and the link itself encrypted
with DPAPI, so that it can be shown again. Links are never logged.

## The gate

`network/gate.py` checks every connection to a hosted network for invited people, before Reticulum gets to see
it. It only uses the encryption and signatures of `RNS.Identity`: X25519, AES and Ed25519.

```text
visitor                                                          host
  "HRMT", E_host(version, own public key, [invitation id, token, name]) ──►
                                    ◄── E_visitor(random value, signature of the host)
  E_host(signature of the visitor) ──►
                                    ◄── E_visitor(signed decision, [network password])
  ◄──────────────────────── Reticulum with access code ────────────────────────►
```

- The signatures include the first message, the random value and the key of the host, so no part
  can be used again in another connection.
- Somebody who does not know the key of the host gets no answer at all.
- The visitor only sends the token to the owner of the key in the invitation, and stops if the proof is wrong.
- Decisions: approved, waiting, declined, removed, expired, revoked, used up, invalid. Only the host counts the uses,
  and one identity uses an invitation only once.
- Later connections need no invitation. The membership of the identity counts.
- At most 32 visitors are checked at the same time, with a limit of 60 seconds, and at most 100 people can
  wait for a decision.

## Problems

| Message | What it means |
|---|---|
| Damaged or incomplete | Copy the whole link again. Line breaks do not matter |
| The signature is not valid | The link was changed. Do not use it |
| Created by a newer version | Update Hermit |
| Waiting for approval | The host has to select **Review**, then **Approve**. Hermit asks again on its own |
| Access refused | Revoked, expired, used up, declined or removed. Ask for a new invitation |
| Not the host that has created the invitation | Somebody else answers at this address. Hermit has sent nothing secret |
