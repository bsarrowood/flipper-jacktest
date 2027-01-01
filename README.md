# flipper-jacktest

Created by: Brad Arrowood  
Created: 2026.12.31  
Last updated: 2026.12.31  
Version: 0.6.1

**Network Jack Tester** is an app for Flipper OS, the system that runs on the Flipper One. Plug a cable into a wall jack, press Run, and one screen says what that jack gives you: link, DHCP, router, DNS, internet, public address, the switch and port behind it, IPv6, and any tagged VLANs. A second screen traces the route to the outside, and a Save key logs each result to a spreadsheet file.

It appears in the Apps list as **Network Jack Tester**; the file is `jacktest.fap.py`. It is a single Python script that runs under the Flipper OS Python Runtime. Nothing needs installing with apt.

The stock Ethernet Tester checks the cable itself: pairs, faults and length. This app starts where that stops.

> **Status:** developed and tested against Flipper OS in an emulator. Much of what this app does depends on real ports and a real network, and has not been seen working on a Flipper One yet. See [Not yet verified on real hardware](#not-yet-verified-on-real-hardware).

## Screenshots

Taken from the Flipper OS emulator's remote view.

| | |
|---|---|
| ![Before a run](screenshots/main-ready.png) Before a run | ![After a run](screenshots/main-result.png) After a run |
| ![IPv6 rows](screenshots/main-ipv6.png) Scrolled down to IPv6 | ![Saved](screenshots/main-saved.png) After Save |
| ![Path screen](screenshots/path.png) The Path screen | ![Port with no link](screenshots/port-no-link.png) A port with no link |

## Files

| File | What it is |
|---|---|
| `jacktest.fap.py` | The app. This is the only file the device needs. |
| `CHANGELOG.md` | What changed in each version. |
| `screenshots/` | The images used on this page. |
| `LICENSE` | MIT. |

## Install

1. Install **Python Runtime** from the App Manager, if it is not installed already.
2. Copy `jacktest.fap.py` into `~/Apps/Network/` on the device.
3. Open **Apps > Network > Network Jack Tester** on the panel.

Two of the checks need root, which the app gets through `sudo` without a password, the same way the stock Ethernet Tester does. If that is refused, the other checks still run and the two rows say `sudo refused` and `not checked`.

## The main screen

| Key | Does |
|---|---|
| Left / Right | Choose the port. The choice wraps. |
| Up / Down | Scroll |
| Run / Stop | Start a test, or end it early and keep what was found |
| Path | Open the Path screen for this port |
| Save / Saved | Add this result to the log. Shown once a test has finished. |
| Close | Close the app |

Run and Path are hidden while the selected port has no link, and appear within a second of a cable going in.

Each port keeps its own result until the app closes, so switching to the other port and back loses nothing. Only one test runs at a time: the port cannot be changed until the test finishes or is stopped.

### The rows

| Row | Shows |
|---|---|
| Port | The selected port. Both built-in ports are always offered, and any other wired adapter follows them. |
| Link | `1Gbps full`, `100Mbps full`, `down`, or `not present` |
| Address | The port's own IPv4 address, or `none` |
| DHCP server | The server that answered |
| Router | The default gateway and its ping time |
| DNS | Each DNS server, up to three, and how long a lookup took |
| Internet | The public address and how long a connection to the outside took |
| Switch | The switch this port leads to, if the switch announces itself |
| IPv6 | The prefix offered here, or `none offered` |

The first eight fit on the screen without scrolling. Switch details and IPv6 are below.

DHCP server, Router, DNS and Internet are laid out in three columns: what was checked, who answered, and how fast.

```
DHCP server  10.0.2.2
Router       10.0.2.2         4ms
DNS          10.0.2.3        83ms
Internet     203.0.113.7     19ms
```

While a test runs, a row with no answer yet reads `asking`, `checking` or `listening 28s`.

### Rows that only appear when there is something to say

| Row | Means |
|---|---|
| `Slow link: check cable pairs` | The link is below 1Gbps. Gigabit needs all four pairs; two give 100Mbps. |
| `Half duplex: check port setting` | A duplex mismatch with the switch |
| `Offered` | DHCP offers something other than the address the port already has |
| `DHCP: 2 servers!` | More than one DHCP server answered. Each is listed with its MAC, its offer and the router it names. |
| `DHCP names` | DHCP names a router the port is not using |
| `DHCP server: port wants login` | The port asked for an 802.1X login and offered nothing |
| `Port login: asked for` | The port asked for a login but let the device on anyway |
| `Vendor` | The maker of the router, the switch, or a separate DHCP server. Needs the vendor table; see [Vendor names](#vendor-names). |
| `Internet: sign-in page` | A sign-in page is answering in place of the web, as on hotel and guest networks |
| `VLANs seen` | Tagged traffic is arriving: this is a trunk port |
| `Listening` | The switch has answered; the app is still listening for tagged VLANs |

### Switch

A managed switch announces itself with LLDP (most makers, every 30 seconds by default) or CDP (Cisco, every 60). The app listens for 35 seconds and shows the first announcement it hears: the switch's name, the port, its description, the port's VLAN, the switch's address and its model. An unmanaged switch says nothing, and the row reads `none heard`. A Cisco switch that only speaks CDP can be missed in 35 seconds; run the test again.

The listen always runs its full time, because tagged VLANs can show up at any point. The other rows fill in within about four seconds. Stop ends the listen early and keeps what was found.

### IPv6

| Row | Shows |
|---|---|
| IPv6 | The first prefix the router offers |
| v6 prefix | Any further prefixes |
| v6 router | The router's address |
| v6 addresses | `by DHCPv6`, when the router says addresses are handed out that way |
| v6 internet | Whether a connection to the outside opens over IPv6, or `no address` when the device has not taken up what was offered |

## The Path screen

Traces the route from the selected port to 1.1.1.1. Each router on the way gets a numbered row with its address and reply time, and one that stays silent reads `no reply`.

| Result | Means |
|---|---|
| `reached in 7 hops` | The far end answered |
| `no reply past hop 4` | Replies stop there. The fault, or a firewall that drops these, is at the next step. |
| `blocked at hop 5` | That router refused to pass the probe on |
| `no address` | The port has no address to send from |

The trace stops after four silent routers in a row or 20 hops, and tries each hop twice. Back returns to the main screen, and a trace under way carries on behind it. Each port keeps its own path.

Switches never appear here. A hop is a device that routes; a switch passes traffic on without being a stop on the route. The Switch row is the only view of those.

## Save and the log

Save adds the result as one line to `~/jacktest/jacktest.csv`. The file is made on the first Save and added to after that, newest at the bottom. It opens in any spreadsheet.

- The key then reads **Saved**, and a row at the bottom shows `line 12, jacktest.csv`. That number is the line in the file, where the heading is line 1.
- Pressing **Saved** adds the same line again, at most once a second. Two or three in a row make a marker that is easy to find later.
- If a path was traced for the port, the line includes it.

The columns, in order:

`Date`, `Time`, `Port`, `Link`, `Address`, `DHCP servers`, `DHCP server`, `Offered`, `Port login`, `Router`, `Router reply`, `DNS 1`, `DNS 1 reply`, `DNS 2`, `DNS 2 reply`, `DNS 3`, `DNS 3 reply`, `Internet`, `Public IP`, `Internet reply`, `Switch`, `Switch port`, `VLAN`, `Switch IP`, `Switch model`, `Switch heard by`, `IPv6 prefix`, `IPv6 router`, `IPv6 internet`, `VLANs seen`, `Path`, `Hops`, `App version`

Things to know about the log:

- **It is kept apart from the app**, in `~/jacktest`, so that replacing or removing the app never touches it. `/home` is shared by every Flipper OS profile, so the log is the same in all of them.
- **The port name does not identify a wall jack.** Every jack tested through eth0 is logged as eth0. On a managed switch the `Switch port` column says which jack it was; otherwise go by the time.
- **Dates and times are the device's.** Flipper OS currently runs on UTC.
- **Details with no fixed count share a cell.** Two DHCP servers are joined with `;`, and hops with `>`, as in `10.0.1.1 1ms > * > 1.1.1.1 12ms`.
- **Names that come off the network are kept as text.** A switch name that starts like a spreadsheet formula gets an apostrophe in front, so it is never run.
- **A newer build with different columns does not mix them into an old log.** The old file is renamed `jacktest-old_build_replaced_<date>_<time>.csv` and a new `jacktest.csv` is started.

To copy the log to a computer:

```
scp user@<device>:jacktest/jacktest.csv .
```

## How it works

The app is in two halves, the same split the stock Ethernet Tester uses.

- **The screen** runs as the ordinary user. The router, DNS, internet, public address, IPv6 internet and path checks run here, because ordinary sockets are enough for them.
- **A helper** runs as root for the jobs that need to read and write whole Ethernet frames: the DHCP question and the listen. It prints one line per result and exits.

Decisions worth knowing:

- **The DHCP check only asks.** It sends a DISCOVER and reads the OFFERs. It never sends the REQUEST that would take a lease, so it changes nothing on the network and leaves the port's own address alone.
- **Every check is tied to the selected port itself**, not only to its address. With both ports cabled, the system would otherwise send everything out of whichever port its own routing prefers, and a test of eth1 could be answered through eth0.
- **The path needs no root.** It sends an echo allowed one router, then two, and so on. The router where the allowance runs out discards the echo and says so, which names it.

## What it puts on the network

Use it on networks you are allowed to test.

On the local network, per run: two DHCP DISCOVERs, a ping of the router, a DNS lookup to each server, one EAPOL-Start (the question "is a login wanted on this port?"), and one IPv6 Router Solicitation. All of these are things any computer sends when it is plugged in. While it listens, the port is in promiscuous mode, which only changes what the port itself accepts.

To the outside, one request each per run:

| Where | Why |
|---|---|
| `1.1.1.1` | The internet check, the public address, and the far end of the path |
| `connectivitycheck.gstatic.com` | The page Android uses to spot a sign-in page |
| `2606:4700:4700::1111` | The IPv6 internet check, only when IPv6 is offered |

Web requests carry the user agent `jacktest`.

## Vendor names

Vendor rows come from the manufacturer table built by [Network Device Scanner](https://github.com/bsarrowood/flipper-netscan). If `netscan.oui.txt` is in the same folder as this app, or where that app keeps its own, it is used. Without it the app works normally and shows no Vendor rows.

## Not yet verified on real hardware

The emulator has one virtual port, no switch, and a network that hides the routers beyond it. These parts are written and tested against stand-ins but have not been seen working on a Flipper One:

- Switch announcements (LLDP and CDP) from a real managed switch
- Router replies on the Path screen: in the emulator the far end answers at hop 1
- Two live ports at once, including each check leaving by the port that was selected
- Link speed, and the slow-link and half-duplex warnings
- Vendor names
- Tagged VLANs
- The port login (802.1X) hint
- IPv6 on a network that routes it
- Sign-in page detection on a network that has one
- The log's dates and times once a time zone can be set

Planned for after the Flipper One is released: running both ports at the same time.

## Credits

The echo code follows the approach of the stock Ping app in Flipper Devices' [flipctl-apps](https://github.com/flipperdevices/flipctl-apps) repository (MIT), and the root helper follows the pattern of their Ethernet Tester. Vendor names come from the IEEE's public registry by way of Network Device Scanner.

## How it was built

This app was written with AI assistance. The code was reviewed by a human who has been programming in Python for years, and it has been tested in emulation until the Flipper One, the device it is meant for, is released. Fixes that come out of testing on the real device will be recorded in [CHANGELOG.md](CHANGELOG.md).

This project is not affiliated with Flipper Devices.

## License

MIT. See [LICENSE](LICENSE). You are free to use, change and share it; the license asks that the copyright notice stays with it.
