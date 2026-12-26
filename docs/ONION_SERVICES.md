# Private onion networks

A private onion network is a [private network](PRIVATE_NETWORKS.md) whose host is only reachable through
Tor. It needs no router settings, no VPN and no public IP address, and the members do not learn the IP
address of the host. The computer of the host must be on, with Hermit running.

## Host a network

1. **Settings → Network → Create Network**, and enter a name.
2. Select **Host Private Onion Network**.
3. Keep **Only people whom I let in**. See [INVITATIONS.md](INVITATIONS.md) for the difference.
4. **Create network**, then **Restart and switch**.
5. Wait for **Private Onion Network** at the lower left, then **Settings → Network → Create invitation**.

| Status | Meaning |
|---|---|
| Waiting for Tor | Tor is not connected yet |
| Starting local server | The listener on this computer is being opened |
| Creating onion service, Publishing onion service | Tor has the key. The address is not known to others yet |
| Private Onion Network, "published" | A directory of Tor has confirmed the upload of the address |
| "reachable" | Hermit has also connected to its own address through Tor |
| Hosting interrupted | Tor has ended or lost its network. The service comes back with the same address |

"Published" and "reachable" are different facts. That this computer reaches itself through Tor is a good
sign, but no proof that everybody else can.

## Join a network

Import an invitation, see [INVITATIONS.md](INVITATIONS.md). Your Hermit starts its own Tor, connects to the
onion address, and asks the host to let you in. The network is shown as connected only after the host has
proved that it has the access data of this network.

## How it works

```text
member: Reticulum ─► tor.exe ─► Tor network ─► tor.exe ─► 127.0.0.1:<free port> ─► gate ─► Reticulum :host
```

- The listener only exists on `127.0.0.1`. It is not reachable from the local network or the Internet.
- Hermit creates the service with `ADD_ONION` over the control connection. It is a normal onion service of
  version 3 with full circuits. Single-hop modes are never used.
- The service has port 4242. The local port is chosen by Windows at every start.
- Before Reticulum sees a connection, the [gate](INVITATIONS.md#the-gate) checks who is there.
- After that, Reticulum additionally protects the interface with an access code (IFAC), as in every private
  network.

Tor could also restrict an onion service to clients with a key (client authorization). Hermit does
not use it: a new key per member would have to be configured before the first connection, and the gate
already decides about every single person, with approval and removal at any time. The consequence is that
somebody who knows the onion address can open a connection. Without knowing the key of the host, which is
only in the invitation, they get no answer.

## The key of the address

Tor creates it. Hermit stores it encrypted with Windows DPAPI in `database\profiles.db`, before anybody
learns the address, and gives it to Tor again at the next start. It is in no invitation, log or release.
The address stays the same as long as this file exists. DPAPI binds it to your Windows user, so a copy
on another computer is of no use.

**New address** gives up the present address for ever. After a confirmation Hermit creates another
one and closes all connections. All invitations with the old address stop working. A member who gets a
new invitation continues with the same identity and history.

## Limits

- Everything goes through the host. If it is off, the members cannot reach each other.
- The host sees who is connected, when, and how much is transferred. It cannot read direct messages between
  others, because they are end-to-end encrypted.
- Connections through Tor are slow. A message usually takes a few seconds, the first one after a start
  up to a minute.
- If the host disappears suddenly, Tor may notice it only after some minutes (up to three in our tests). Until then Hermit
  still shows the network as connected. A message that is sent in this time gets the state "Delivery status unknown", and
  Hermit asks before it sends it again. After that Hermit connects again by itself.
- Somebody who watches the Internet connection of the host for a long time may recognise patterns. That is a
  known limit of onion services.
