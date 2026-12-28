# Hermit protocol, version 1

Read receipts and groups need messages that a normal LXMF program does not know. Hermit sends them as
**normal, signed LXMF messages** and uses the two fields that LXMF reserves for applications. There is no
own cryptography and no own transport.

| LXMF field | Content |
|---|---|
| `FIELD_CUSTOM_TYPE` (0xFB) | `hermit` |
| `FIELD_CUSTOM_DATA` (0xFC) | Dictionary with `v` (version, 1), `t` (type) and the values below |

The title and content are empty, except for `group_message`, whose text is the normal content. Hermit
never shows an event as text. Direct text messages have none of these fields and are ordinary LXMF.
Replies in direct conversations use `FIELD_REPLY_TO` (0x30) and `FIELD_REPLY_QUOTE` (0x31) of LXMF, see
[REPLIES.md](REPLIES.md).

## Compatibility

Before the first event, Hermit opens a link to the other address and sends the Reticulum request
`/hermit/capabilities`. The answer is `[version, [features]]`, for example `[1, ["groups", "receipts", "replies"]]`.
Programs that do not know the request do not answer, and then get no events. Hermit only answers
somebody who is allowed to write to the user. A positive result is kept for 30 days, a missing
answer for 12 hours. Any received event also ends an earlier negative result. Silence only counts on a link that was opened for
the question, because Reticulum can believe for minutes that an older link is still open.

## Types

`g`: group id, 16 random bytes. `r`: revision, from 1. `i`: 16 random bytes. Addresses have 16 bytes.

| `t` | From → to | Values |
|---|---|---|
| `read_receipt` | Recipient → author | `ids`: up to 64 LXMF message ids of 32 bytes |
| `group_invite` | Owner → invited person | `g`, `i` (invitation), `name`, `n` (number of members) |
| `group_accept` | Invited person → owner | `g`, `i`, `name` (own display name) |
| `group_decline` | Invited person → owner | `g`, `i` |
| `group_member_added`, `group_member_removed`, `group_rename`, `group_state_update` | Owner → member | `g`, `r`, `name`, `m`: complete list of `[address, name, revision of joining]`, the owner first |
| `group_member_removed` without `m` | Owner → former member | `g`, `r`, `i` (the invitation that has ended) |
| `group_closed` | Owner → member | `g`, `r` |
| `group_message` | Member → member | `g`, `i` (id, the same in every copy), `r` (revision known to the author), optional `re`: the message that this one answers, as `i` (id), `a` (address of its author) and optional `q` (quotation) |
| `group_leave` | Member → all others | `g`, `r` |
| `group_state_request` | Member → owner | `g`, `r` (own revision, may be 0) |
| `group_read_receipt` | Member → author | `g`, `ids`: up to 64 ids of group messages |

## Checks on receipt

1. LXMF verifies the signature. Without a valid one, nothing below happens.
2. The format is checked completely. Unknown versions and types, wrong lengths, repeated members and lists
   with more than 128 members are discarded.
3. The sender must be entitled:

| Event | Accepted only if |
|---|---|
| Read receipt | The sender is the recipient of exactly this message, and it was sent by this profile |
| Invitation | Privacy settings allow it, and the sender is not blocked |
| Accept, decline | This user owns the group, and the id belongs to an open invitation of the sender |
| List, removal, closing | The sender is the owner who sent the accepted invitation, and the revision is newer |
| Group message | The sender is a member in the known list |
| Leave | Affects only the sender |

An unusable `re` is ignored, and the message is still shown. `q` is a claim of the sender and never replaces the original.

4. Repetitions have no effect. An event is identified by its content, not by its arrival.

A read receipt never causes another event, so there are no loops. A message that is `Read` or `Delivered`
never returns to an earlier state.

## Delivery of events

Events wait in the table `outbox` until LXMF confirms them. They are repeated after 1, 5, 15, 30 and then
every 60 minutes, and at once when a verified message of the recipient arrives. Receipts expire
after 7 days, changes by the owner after 30 days.

## Changes to this protocol

A new `v` is needed if an existing program would misunderstand something. New optional values and new
features can be added within version 1, because unknown values and features are ignored.
