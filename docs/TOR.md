# Connections through Tor

Hermit can route the Reticulum connection of a network through Tor. It brings its own, unchanged
`tor.exe` of the Tor Project. An installed Tor Browser is neither needed nor used.

How to host a network that is only reachable through Tor is described in
[ONION_SERVICES.md](ONION_SERVICES.md).

## Use it

| Network | How |
|---|---|
| Public network | **Settings → Network**, Connection transport **Tor**, enable **Connect to a public node**, **Apply settings**, restart |
| Private onion network | Always uses Tor |
| Private TCP network on a public address | Select **Connect through Tor** when you join. The host does not need Tor |
| Private Local Network, Local Only, hosting over TCP | Not possible. These need direct connections |

Reticulum can only start once per process, so another transport needs a restart. Going back from Tor to
direct connections needs a confirmation, because the endpoint then sees your IP address.

**Test connection** uses the selected transport. With Tor it starts the Tor program if necessary, and
Tor looks up the host name. It only shows that the TCP port answers, not that a Reticulum node runs there.

## How it works

```text
Hermit.exe                                        tor.exe (own process)
  Reticulum ── OutboundInterface ── python-socks ──► SOCKS 127.0.0.1:<free port> ──► Tor network ──► node
  TorManager ── ControlConnection ─────────────────► control 127.0.0.1:<free port>
```

- `network/tor/manager.py` starts one Tor process for one data directory. Tor chooses free ports, so
  several instances of Hermit and a Tor Browser do not disturb each other.
- The control port needs a cookie file, which Tor creates again at every start. Hermit proves that it knows
  the cookie without sending it (SAFECOOKIE).
- Tor ends when Hermit ends, also if Hermit crashes: the process belongs to the control connection
  (`TAKEOWNERSHIP`) and watches the process id of Hermit. Hermit only ever stops its own process.
- `network/outbound_interface.py` is a Reticulum TCP interface that only opens its socket in another way:
  through `network/connector.py`. No library is modified, and nothing changes the sockets of other code.
- Host names go to Tor as text. Hermit does not look them up.
- Each start uses new SOCKS credentials. Tor therefore does not share circuits with an earlier session.

The state in the interface comes from Tor itself: the bootstrap progress, whether it has a circuit, and
whether its network answers. A running process alone is never shown as a connection. "Tor connected" and
"Reticulum connected" are two different facts, and the connection panel shows both.

| State | Meaning |
|---|---|
| Starting, Loading network information, Building the first circuit | The start, usually 5 to 60 seconds, and several minutes in a network where Tor stalls |
| Connected | Tor has a circuit. The Reticulum node may still be unreachable |
| Disconnected | Tor has lost its network, or the process has not answered for 15 seconds. It continues to try |
| No progress | No progress for a minute. The Internet connection is missing, or Tor is blocked |
| Restarting | The process has ended unexpectedly, or was silent for two minutes. Hermit starts it again, with growing pauses |
| Cannot start | `tor.exe` is missing or was changed. A virus scanner may have removed it |

## Kill Switch

It is active whenever a network uses Tor, and there is no switch to turn it off. It protects Hermit, not
other programs, and it does not touch the Windows firewall.

1. **One policy.** `core/network_policy.py` derives what is allowed from the profile alone. With Tor,
   that is nothing except connections to this computer.
2. **The configuration** (`NetworkConfig.for_profile`) contains no local discovery and no direct
   interface. A saved setting such as local discovery stays saved, but has no effect.
3. **Every interface asks** the policy before it opens anything.
4. **A guard for the whole process** (`network/guard.py`) sees every socket operation of Python before it
   happens. It refuses connections, listeners and name lookups that do not stay on this computer,
   whichever library asks for them.

If Tor is missing, Hermit shows **Connection blocked**. Messages stay at "Waiting to send" without a time
limit, belong to their network profile, and are sent when Tor is back. Hermit never changes to a direct
connection on its own.

Limits: the guard works for Python code. Native code that opens sockets without Python would not be seen.
Hermit contains no such code that uses the network, and the tests check from outside, with the tables of
Windows, that the process has no other connection. Hermit is not a firewall for malware.

## What Tor protects, and what it does not

| Who | Sees | Does not see |
|---|---|---|
| Your Internet provider | That you use Tor, when, and how much | Your node, host and contacts |
| Reticulum node, or host of a TCP network | A Tor exit, when you are connected, your LXMF address if you announce it | Your IP address |
| Tor exit | The address of the node, and encrypted Reticulum packets | Your IP address, contents |
| Host of an onion network | Your LXMF address, your name in this network, when you are connected | Your IP address |
| Members of an onion network | Addresses and names that are announced or shared in groups | IP addresses |

Tor does **not** protect against somebody who observes both ends of a connection, against malware, or
against what you write yourself. The message history on your disk is not encrypted. Hermit has not been
audited, and it does not promise anonymity.

## Problems

| Problem | What to do |
|---|---|
| "No progress" | Check the Internet connection and the clock of the computer. Where Tor is blocked, this version cannot connect: bridges are not supported yet |
| The progress stops for a minute or longer, and goes on later | Some networks let connections of Tor stall. Hermit keeps trying, and nothing is sent directly. Compare with another Internet connection, for example a mobile hotspot |
| "The Tor program is missing" or "differs" | Unpack Hermit again, and allow the folder `tor` in the virus scanner |
| Tor is connected, the public node is not | Many nodes do not accept Tor. Try another one, or an onion address |
| The host has disappeared | Members notice it after less than two minutes and connect again when the host is back |
| The onion address is not found | The host is off, or was started a moment ago. Wait one or two minutes |
| Windows asks about the firewall | Not necessary for Tor. Hermit only makes outgoing connections |

The log is `%LOCALAPPDATA%\Hermit\logs\hermit.log`. It contains the states of Tor, but no onion addresses.

How to update the Tor program is described in [BUILDING.md](BUILDING.md).
