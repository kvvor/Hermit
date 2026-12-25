# Group messaging

There is no server for groups. A group is a list of members that its owner maintains. Whoever
writes a message sends one individually encrypted copy to every other member.

## Use

- **New conversation → New group** (Ctrl+G): name, contacts, **Create group**. Everybody
  gets an invitation, and nobody becomes a member without accepting it.
- An invitation names the group and the person who invites. Accepting it reveals your name and
  messaging address to all present and future members. The list of members is only sent to members.
- The icon at the top right shows the members. The owner can invite, rename, remove members and close
  the group. Members can leave.
- A group belongs to one network profile. Only contacts of that profile can be invited.
- The limit is 32 people including the owner.

Every recipient needs Hermit 0.2 or later. Other LXMF programs do not understand groups. Hermit asks
the other program first and never sends it something that would appear as a confusing message.

## Delivery

| Text | Meaning |
|---|---|
| Delivered 3/4 | The devices of 3 of 4 recipients have confirmed their copy |
| Read 2/4 | 2 of 4 recipients have sent a read receipt |
| Clock | At least one copy is still on its way |

**Info** shows the state of every recipient. **Retry** only repeats copies that were not
delivered. The recipients are fixed when the message is written. Somebody who joins later does not
see older messages.

Both sides have to be online at the same time, as with direct messages. There is no server that
stores a message for a member who is offline.

## Membership

The owner is the only one who can change a group. Every change gets a higher revision and contains
the complete list, so lost or late changes do no harm: the highest revision counts.

| Situation | What happens |
|---|---|
| Message with an older revision | Accepted if the author is still a member |
| Message with a newer revision | Held back until the owner's list has arrived |
| Member knows of a newer list, but does not have it | Cannot write until the owner has confirmed the members |
| Member leaves | All others are told directly, also if the owner is offline |
| Owner is offline | Members can write to each other. Nobody can be invited or removed |
| Member hears nothing from the owner for 7 days | Asks for the current list at the next start |
| Invitation or change cannot be delivered | Repeated with growing pauses for 30 days |

## Limits you should know

- **Removing somebody is not immediate.** Members who are offline, or who cannot reach the owner, keep
  sending to the removed person until they learn of it. Delivered messages cannot be taken back.
- **There is no common group key.** Every copy has the encryption of a direct LXMF message.
  Hermit does not promise more, for example no special protection of old group messages after
  the theft of a key.
- **Members can deceive.** A member can send different texts to different members, or leave out
  some of them. Hermit does not compare what the others have received.
- **The order may differ** between members, because there is no common clock.
- **Only one owner.** Ownership cannot be transferred. If the owner's identity is lost, the group
  can still be used, but no longer changed.
- **Do not restore an old backup of the owner's database.** Its revisions would be older than those that
  the members know, and they would ignore new changes. Create a new group instead.
- A closed group cannot be opened again. The names of members are those with which they joined.
- Somebody you have **blocked** is not removed from a common group. You see nothing from that
  person, and your messages are not sent to them.
- Members who are not in your contacts are always shown with a part of their address, because
  everybody can choose any name.
