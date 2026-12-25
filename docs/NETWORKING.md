# Networking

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
clients. Only use endpoints that you trust.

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

RNS reconnects every five seconds after an interruption. Hermit announces its address again after a
reconnection, with growing pauses if the connection is unstable.

## Configuration

Hermit writes its own Reticulum configuration to the `reticulum` folder of the profile at every
start. It never reads or changes `~/.reticulum`. Transport is off, so Hermit does not forward
traffic of others.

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
