# Networking

This document describes direct connections in the public network, and what all modes have in common. See also
[PRIVATE_NETWORKS](PRIVATE_NETWORKS.md), [TOR](TOR.md) and [ONION_SERVICES](ONION_SERVICES.md).

## Addresses

The **LXMF address** (32 hexadecimal characters) is the only thing others need. It is derived from
the public key of the identity. The *identity hash* in the settings looks similar, but it cannot
receive messages.

Knowing an address is not the same as being able to reach it:

| Shown in the chat | Meaning |
|---|---|
| Not discovered yet | The address is valid, but its key is unknown |
| Identity known, no route yet | The key is known, but there is currently no route |
| Direct route known / Route known, 3 hops | A route exists. This is **not** an online status |

## Proof of work

Since RNS 1.6 every address needs a proof of work before other nodes accept its announcement.
Hermit computes it once on a separate thread. The duration is random. On the
development computer it took between 1 and 105 seconds. Until it is finished, others cannot find a new user,
but the new user can already write to others.

## Local network

Hermit uses the Reticulum `AutoInterface`: IPv6 link-local multicast for discovery and UDP for
data. No router configuration or Internet connection is needed.

| Port | Use |
|---|---|
| UDP 29716, 29717 | Discovery |
| UDP 42671 | Data |

Hermit tests every network adapter first and skips those that cannot be used, because a single
unusable adapter would stop the whole interface. It never changes firewall rules. Windows asks
on the first start, or you can allow the program yourself in the firewall settings for private
networks.

Two instances on the **same** computer cannot use the local network at the same time, because
they need the same port. Use a TCP endpoint for that.

## TCP endpoint

For connections over the Internet, both people connect to the same Reticulum *transport node*.
It forwards encrypted packets and cannot read messages, but it sees the IP addresses of its
clients. Only use endpoints that you trust. With the transport **Tor** it does not see your IP address.

### Run your own endpoint

On a computer or server that both people can reach:

```text
python -m pip install rns
rnsd --exampleconfig
```

Create `~/.reticulum/config`:

```ini
[reticulum]
  enable_transport = Yes
  share_instance = Yes

[interfaces]
  [[Hermit endpoint]]
    type = TCPServerInterface
    enabled = Yes
    listen_ip = 0.0.0.0
    listen_port = 4242
```

Start it with `rnsd`. The firewall of that computer must allow TCP port 4242, and at home the
router must forward it. In Hermit, open **Settings → Network**, enable the TCP connection, enter
the public name or IP address and the port, apply, and restart Hermit.

For a closed circle of people a [private network](PRIVATE_NETWORKS.md) is simpler: one of them
hosts it in Hermit, without `rnsd`.

RNS reconnects every five seconds after an interruption. If automatic announcements are on, Hermit then
announces the address again, with growing pauses if the connection is unstable. If they are off, see
"Why others may not reach you" in [PRIVACY.md](PRIVACY.md).

## Public nodes

The field **Hostname or IP address** suggests some public nodes. Choosing one also enters its port. You
can type any other hostname, IPv4 or IPv6 address, and change every port.

| Name | Address | Documented by the operator |
|---|---|---|
| RMAP Backbone 1 | rmap.world:4242 | https://rmap.world/services.html |
| RMAP Backbone 2 | rmap.world:4343 | https://rmap.world/services.html |
| NEPAMesh | reticulum.nepamesh.com:4242 | https://nepamesh.com/nepamesh-reticulum-primer/ |
| Chicagoland Reticulum | rns.reticulum.world:6666 | https://reticulum.world/configs.html |
| ReticulumNet Netherlands | node.reticulumnet.nl:4242 | https://www.reticulumnet.nl/en/ |

The addresses come from the pages of the operators. Nobody has promised that these nodes accept connections
from Tor. On 2026-12-24
rmap.world:4242 accepted a TCP connection. **Nothing else was tested with these nodes.** They are run
by volunteers, may disappear at any time, and see your IP address. Being in the list is no
recommendation. The former official test network of Reticulum was shut down and is not included.

Hermit contacts a node only after **Apply settings** and a restart, or when you click **Test
connection**. Neither opening the list, nor choosing, nor typing causes any connection. The test opens a TCP
connection and closes it. It cannot tell whether a Reticulum node answers.

| Mode | The field |
|---|---|
| Public Network | Visible. Active if the TCP connection is enabled |
| Public Network with Tor | Visible. The same nodes, reached through Tor. An onion address can be typed, too |
| Private Network | Not shown. A member only sees the address of its own host |
| Local Only | Not shown, because this mode has no TCP connection |

### Add a node to the list

Edit `src/hermit/resources/network/public_nodes.json` and build again. Every entry needs `id` (unique),
`name`, `host`, `port`, `interface` (always `TCPClientInterface`), `operator` and `source`, the https
address of a page on which the operator documents the node. An invalid entry is left out and mentioned in
the log. If the whole list is damaged, every address can still be typed.
`tests/unit/test_public_nodes.py` checks the list.

## Configuration

Hermit writes its own Reticulum configuration to the `reticulum` folder of the profile at every
start. It never reads or changes `~/.reticulum`. Transport is off, so Hermit does not forward
traffic of others. The only exception is the host of a private network, which forwards between the
members of this network.

### Why Hermit does not use a shared instance

Reticulum programs can share one instance per computer. This was tested with RNS 1.6.2 and two
separate configuration folders:

- The first program became the shared instance with its own interfaces.
- The second program attached to it as a client. Its own TCP interface was **not started**, and the
  status of the shared interfaces was not available to it.

With sharing enabled, another program would silently decide which networks Hermit uses, and
Hermit could not show a truthful status. Hermit therefore always runs its own instance
(`share_instance = No`). The disadvantage is the port conflict on the local network described
above. Hermit reports it and continues with TCP.

## Command line probe

`tools/network_probe.py` uses the same services as the desktop application.

```powershell
$probe = "tools\network_probe.py"
.venv\Scripts\python.exe $probe --data-dir C:\Temp\a address
.venv\Scripts\python.exe $probe --data-dir C:\Temp\a --tcp HOST:PORT listen --echo
.venv\Scripts\python.exe $probe --data-dir C:\Temp\b --tcp HOST:PORT send ADDRESS "Hello" --wait-reply 30
```

The exit code of `send` is 0 only if the delivery was confirmed.
