# Discovery

The section **Discovery** lists the users whose LXMF announcement this Hermit has received in the open network.
You can write to them without typing an address.

## Where the entries come from

Whoever wants to be found announces a public key and an address, and optionally a name. Reticulum passes
that on to every node of the network. Hermit receives these announcements anyway, because it needs
them for the routes. Discovery only remembers them. It **sends nothing**, asks no server, and works without
announcing yourself.

An entry is **not** proof that somebody is online now, that the name is true, or that they use Hermit. The list
says when the announcement arrived, and nothing else. Only LXMF delivery addresses are shown. Announcements of
other Reticulum services are ignored.

| Shown | Source |
|---|---|
| Name | Chosen by the user. Cleaned of control characters, shortened, and shown as plain text |
| Address | Part of the announcement, and checked by Reticulum with its signature |
| First discovered, last announced, announcements | Counted by this Hermit |
| Route distance | Hops of the announcement. Says nothing about the place |
| Received through | The interface of this Hermit |

Hermit does not show a country, IP address, device or program, because it does not know them. Answers to
route requests are not counted as announcements.

## Use it

- Search by name or address, filter (All, Recent, Contacts, Unknown, Blocked) and sort.
- **Send message** opens a conversation. The address is only added to the contacts with the first message, so that
  the answer can arrive. The other side sees a message request.
- **Remove from discovery** deletes the entry, not the contact and not the messages. It comes back with the next
  announcement.
- **Announce myself** publishes your own address once, at most every 30 seconds.

## What is stored

| Setting (**Settings → Privacy**) | Default |
|---|---|
| Show discovered users | On. Off means that Hermit remembers nobody |
| Save discovery history | **Off.** The list only exists in memory until Hermit is closed |
| Keep discovery history for | Current session only, 1 hour, 24 hours, 7 days, 30 days, until manually cleared |
| Maximum stored peers | 1000, from 100 to 10,000. The oldest entries leave first |
| Hide blocked users | On |
| Clear discovery history | Deletes everything, after a question |

A saved history is in the table `discovered_peers` of the database of the profile. It is not encrypted, like the rest
of the database. Switching the history off deletes what was saved. Every network profile has its own list:
people of one network never appear in another one.

## Your own visibility

These settings do not hide you. Whether you are announced is decided in the network settings, see
[PRIVACY.md](PRIVACY.md#announcements).

## Many announcements

On a large network they arrive all the time. The network threads only change a table in memory. The interface is
told at most twice per second, the list only paints the visible rows, and changes are written to the
database in groups every five seconds.
