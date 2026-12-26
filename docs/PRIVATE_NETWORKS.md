# Private networks

A private network is a Reticulum network of its own, protected with an identifier and a password.
Only computers with both values can take part. It is not connected to the public network.

There are three kinds:

| | Private Local Network | Private TCP Network | Private Onion Network |
|---|---|---|---|
| For members | On the same Wi-Fi or Ethernet | Who can reach the host directly or with a VPN | Anywhere |
| Router settings | None | Port forwarding, or a VPN | None |
| Host sees the IP address of a member | There is no host | Yes | No |
| Members see the IP address of the host | Yes | Yes | No |
| Who can join | Whoever has the password | Invited people, or whoever has the password | Invited people, or whoever has the password |
| Speed | Fast | Fast | Slow |

A network of invited people is the default if somebody hosts it. Hermit then creates the password itself and only
gives it to members, so nobody has to type it. See [INVITATIONS.md](INVITATIONS.md) for invitations and members, and
[ONION_SERVICES.md](ONION_SERVICES.md) for networks through Tor.

## The three modes

| | Public Network | Private Network | Local Only |
|---|---|---|---|
| Who can take part | Everybody | Members, or whoever has the identifier and the password | Everybody on the same local network |
| Connections | Local discovery, and one TCP endpoint of your choice | Exactly one protected interface | Local discovery |
| Access control | None | Interface Access Codes (IFAC) of Reticulum | **None** |
| Leaves the local network | Yes, with TCP enabled | Only to the host you entered | Not by Hermit, but another Reticulum node on the network may forward traffic |

Messages are end-to-end encrypted in every mode. A private network additionally keeps others out.

## Every network is a separate profile

Each network profile has its own identity, address, contacts, groups, history, waiting messages
and settings. Nothing links the address in one network to the address in another one. Appearance
settings are shared.

Reticulum can only start once per process, so switching the network restarts Hermit. Select the
network in **Settings → Network → Active network**, then **Restart and switch**. The old
profile is completely closed before the new one is opened.

Hermit never changes the network on its own. If a private network does not work, Hermit shows the
error and stays without a connection. It never falls back to the public network.

## Create a private network on the local network

1. **Settings → Network → Create Network**.
2. Enter a name. It is only for you.
3. Keep the generated identifier, and select **Generate password** or enter at least 12 characters.
4. Select **Private Local Network**, then **Create network**.
5. Select **Copy connection details** and **Copy password**, and give them to the members in
   two different ways.
6. Select **Restart and switch**.

## Host a private TCP network

One member hosts the network, and all others connect to that computer. It must be on and Hermit
must be running, otherwise nobody can communicate.

1. As above, but select **Host Private TCP Network**.
2. Choose the listen address. The list shows the addresses of your network adapters.
3. Enter a port, for example 4242, and switch **Enable hosting** on. Without it Hermit
   accepts no connections.
4. Choose who can join. **Only people whom I let in** works with [invitations](INVITATIONS.md).
5. Allow Hermit in the question of the Windows firewall. Hermit never changes the firewall itself.

### Do I need a VPS or router settings?

| Where the members are | What is needed |
|---|---|
| Same Wi-Fi or Ethernet | Nothing. Use the address of this computer in the local network |
| Different places, common VPN such as Radmin VPN, Tailscale or WireGuard | Nothing else. Choose the VPN address as listen address |
| Different places, no VPN, host has a public address | A port forwarding in the router, and a firewall rule |
| Host behind CGNAT, without VPN | Not possible directly. Host an [onion network](ONION_SERVICES.md), use a VPN, or a server with a public address |

With **CGNAT** a provider shares one public address between many customers. A port forwarding in your
own router then has no effect. You probably have CGNAT if the address that your router shows
differs from the one that a website shows. **Double NAT**, two routers in a row, needs a
forwarding in both.

## Join a private network

With an invitation: **Settings → Network → Join Network**, then paste the link or use the QR code. The rest is in the
invitation. Without one:

1. **Settings → Network → Join Network → Enter network details manually**.
2. Enter the identifier, the password, and for a TCP network the address and port of the host.
3. **Connect** saves the data and restarts Hermit in the new network.

The kind of the network, for example "Private TCP Network", only appears as the status after another member has
proved that it has the same access data. "Connected — private network not verified" means that a computer answers, but
that this proof is missing. The usual reason is a wrong password or identifier. Hermit cannot
tell which of them is wrong, because Reticulum silently drops packets with a wrong code.

After that, exchange addresses as in every other network: **Settings → Profile → Copy address**.
You have another address in every network.

## Forwarding

| Node | Passes packets on |
|---|---|
| Host with hosting enabled | Yes, but only between the members of this network. It has no other interface |
| Member of a private network | No |
| Public and Local Only profile | No |

A private host answers searches of its members for each other, so nobody has to be announced.

## The password

- It is encrypted with Windows DPAPI for your Windows user and stored in `database\profiles.db`.
- Hermit gives it to Reticulum in memory. It is **not** in the configuration file, in no log and in
  no message. While Hermit runs, it is in the memory of the process.
- Members prove its possession with a signature. In a network of invited people, the host sends it to every member at
  each connection, encrypted for this member. In all other networks Hermit never sends it.
- Hermit has no universal password, and none is contained in the program.
- **Change password** in a network of invited people gives the new one to all members by itself. Otherwise it only
  changes this computer, and every member has to enter the new one. There, that is the only way to exclude
  somebody who knows the old one.

## What the protection can and cannot do

- IFAC keeps out everybody without the access data: other packets are dropped before they are
  processed. It is not a second end-to-end encryption.
- All members share **one** password. The network cannot distinguish members by it, and everybody who
  has it can pass it on. In a network of invited people that is not enough to get in, because the host also
  checks the identity.
- An observer of the connection sees that two computers communicate, when, and how much. The
  host sees the IP address of every member, except through Tor.
- On a local network, the network identifier also separates the discovery, but that is no protection.
- The packets of a private network look like random data, but Hermit does not hide that it is running.

## Leave or delete a network

**Settings → Network → Manage Profiles**. **Leave Network** forgets the password and keeps the
history. **Delete** permanently removes the identity, contacts and messages of this network, after a
question. The original public profile cannot be deleted.
