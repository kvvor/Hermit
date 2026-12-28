# Replies

A reply names one earlier message of the same conversation. It works in direct conversations and in groups.

## For users

| Action | How |
|---|---|
| Reply | The arrow beside a message, **Reply** in its menu, or a double click beside the text |
| Choose another message | `Ctrl`+`Up` or `Ctrl`+`Down` in the text field |
| Cancel | The cross above the text field, or `Esc`. The text stays |
| Go to the original | Click on the quotation. Older parts of the history are loaded for it |
| Go back | **Return to reply** |

A draft and the message that it answers belong to one conversation, and are still there after a visit to another one.
They are not saved when Hermit closes.

## How a message is named

Only identifiers that both sides know are used, never the numbers of the local database.

| Conversation | Identifier |
|---|---|
| Direct | The LXMF id, 32 bytes. LXMF derives it from the sender, the recipient, the time and the content |
| Group | The random id of the group message, 16 bytes, together with the address of its author. Each member gets a separate LXMF message, so an LXMF id would mean nothing to the others |

A reference is only looked up in the conversation in which the reply has arrived. The same identifier in another
conversation or group is never found, opened or mentioned.

## Direct messages

Hermit uses the two fields that LXMF defines for this purpose. They are not an invention of Hermit:

| Field | Content |
|---|---|
| `FIELD_REPLY_TO` (0x30) | LXMF id of the original, 32 bytes |
| `FIELD_REPLY_QUOTE` (0x31) | Beginning of the original, UTF-8, at most 120 bytes |

They are only sent if the other program has said that it knows `replies` (see
[HERMIT_PROTOCOL.md](HERMIT_PROTOCOL.md#compatibility)), or has used these fields itself. No announcement is needed for
that. Every other program gets an ordinary text:

```text
> Are you coming on Friday?

Yes, at seven.
```

The quotation has no name, because names in the contact list are private. The first attempt decides which form is used, and it is
saved. All later attempts are identical, so that LXMF recognises them as the same message.

It was not possible to test which other programs show the fields 0x30 and 0x31.

## Groups

A `group_message` has the optional value `re`:

| Value | Content |
|---|---|
| `i` | Id of the original, 16 bytes |
| `a` | Address of its author, 16 bytes |
| `q` | Beginning of the original, at most 120 bytes, optional |

A member with Hermit 0.3.0 gets the quotation as text instead, with the name that the group knows.

**New members.** Whoever has joined after the original was written gets neither its text nor its beginning. They only see
that something was answered. For each member, the author's program compares the revision of the original with the one in which the
member has joined.

## What the recipient sees

| Situation | Shown |
|---|---|
| The original is on this device | Its real author and its real beginning. The transmitted quotation is discarded |
| It is not there, but the reply has a quotation | The quotation with the remark that nobody can check it |
| It is not there, without a quotation | "Original message unavailable" |
| It arrives later | The quotation changes by itself |
| The reference is damaged | The message without a reference |

Hermit never asks other people for a missing message, and never opens another conversation because of a reference.

A quotation is untrusted text: one line, at most 140 characters, without control characters, HTML or links. The author of a reply can
write any quotation. That is why it is never shown as confirmed text of somebody else.

## Storage

The table `message_replies` (schema 4) contains the identifier, the author for groups, and how the reply was sent. The text
of the original is looked up whenever it is shown, and not copied. So a deleted message also disappears from the quotations of
this device. A transmitted quotation is only kept while the original is missing. Replies that wait for a list of members
keep their reference in `held_group_messages`.

A reply waits like every other message while the recipient cannot be reached. If Hermit is closed before it was sent, it
is shown as not sent, and **Retry** sends it with the same reference.

## Original message unavailable

1. It was deleted on this device.
2. It has not arrived. In a group, each member gets messages separately, so one of them can be missing or late.
3. You have joined the group after it was written.
4. You use a new identity, or another network with a history of its own.
5. The author has replied to a message that only their own device had. Hermit itself does not offer that.

Nothing is broken in these cases. The reply itself is complete.

## Files in the source code

`core/messaging_service.py`, `core/group_messages.py`, `core/protocol.py`, `utils/quotes.py`, `storage/repositories.py`,
`ui/components/quote.py`, `ui/components/composer.py`, `ui/components/message_history.py`, `ui/conversation_view.py`
