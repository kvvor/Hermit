# Privacy settings

All of them belong to one network profile and are stored only on this computer.

## Who can message me

| Setting | Message of an unknown sender | Group invitation of an unknown sender |
|---|---|---|
| Everyone | Appears at once, the sender becomes a contact under the address | Appears |
| Message requests (default) | Appears as a request. You can accept, ignore or block | Appears |
| Contacts only | Discarded without a notice | Discarded without a notice |

Contacts can always write, and members of your groups can always write in the group. Unverified
messages are never shown, whatever the setting.

**The filter works on this computer, not in the network.** LXMF confirms a message before Hermit
can decide about it. A sender who was filtered may therefore see "Delivered".

## Blocked users

Blocking discards direct messages, invitations, group messages, and receipts from an address. It hides
the conversation, sends no receipts, and leaves the address out of your own group messages. The
other side is not told. Unblock the address under **Settings → Privacy**, and the
conversation comes back unchanged.

A new identity costs almost nothing in Reticulum. Blocking an address does not stop a determined
person. **Contacts only** does.

## Read receipts

They are off by default. If you switch **Send read receipts** on, Hermit sends one when all of these
are true:

- the conversation is open, and the message itself is inside the visible area for a moment,
- the Hermit window is active, not minimised, and not covered by a dialog,
- the sender is accepted and not blocked, and the message was not read before the update to 0.2,
- the program of the sender supports receipts.

Receiving, storing or a notification never cause one. A receipt that cannot be delivered is repeated
for 7 days. Switching the option off also discards the waiting ones. The decision about a message is
made once: what you have seen while the option was off gets no receipt later. In a group, only
the author gets the receipt.

A receipt is a statement of the other person's program. It proves that the message was displayed, not
that somebody read it. "Delivered" without "Read" says nothing at all, because receipts may be off.

## Announcements

An announcement publishes your LXMF address, your public key and your **display name** to the connected
network, where every node may store it.

- New profiles start with **automatic announcements off**. A profile of version 0.1 keeps them on, as
  before, and Hermit asks once.
- **Announce now** sends one announcement and does not change the setting.
- If they are on, Hermit announces the address after the start, after a new connection, and every six
  hours, with growing pauses if a connection is unstable.

### What still happens with the option off

- **Reticulum answers a search for your address.** Somebody who already knows it can ask the network
  for a route. The answer is technically an announcement that is only sent as a reply. Hermit does not
  suppress this, because nobody could write to you otherwise.
- A connection check in a private network uses the identity of the *network*, not yours.
- Addresses that were announced earlier stay known to others for some time.

### Why others may not reach you

A public transport node forgets the route to you when your connection ends, and it does not
search for addresses that it does not know. With announcements off, others can write to you first only
after you have used **Announce now** since your last start or reconnection. Hermit shows a hint
in this situation.

You can always write first. Answers and receipts then use the connection that you have opened.
Private networks hosted by Hermit do not have this problem, because their host searches for the members.
This was measured with a real Reticulum transport node on one computer, not with the public nodes.

## What Hermit does not hide

See [SECURITY.md](../SECURITY.md). A public node sees your IP address and when you are online. Hermit is not
an anonymity tool.
