#!/usr/bin/env python3
# /// flipctl
# name = "Network Jack Tester"
# version = "0.6.1"
# icon = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAA4AAAAOCAYAAAAfSC3RAAAANUlEQVR42mNgoBD8JxGjaCTFEgwOIXoQaSTbj/TV+J+AAXjV/CfWJmJMJcY1WE3/T0naxQAAtbA5x0UeOPsAAAAASUVORK5CYII="
# status = true
# ///
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Brad Arrowood
# https://github.com/bsarrowood/flipper-jacktest
"""Network Jack Tester: what a wired port gives you, from the link up.

Created by: Brad Arrowood

Plug a cable in, press Run, and one screen answers the questions you would ask at
a wall jack:

  Link       is there one, and at what speed
  DHCP       who answers, what they offer, and whether more than one server does
  Router     does it reply, and is it the one DHCP names
  DNS        does each server answer a lookup
  Internet   can a connection get out, under which public address, and is a
             sign-in page in the way
  Switch     which switch and port this is, if the switch announces itself
  IPv6       is it offered here, and does it reach the outside
  VLANs      which tagged networks pass through the port, if any do

Save adds the result as one line to ~/jacktest/jacktest.csv, a spreadsheet file
with a column per detail, so a day of jacks can be sorted and compared in one
place. The file is made on the first Save and added to after that. Saving the
same result again adds the line again, which makes a marker to find later.

Each port keeps its own result, and its own path, until the app closes, so
switching ports and back loses nothing.

The Path key, beside Run, opens a second screen that traces the route out: every router
between this port and the outside, in order, each with its reply time. Switches
never show there, because a switch passes frames on without being a stop on the
route; the Switch row is the only view of those.

The stock Ethernet Tester covers the cable itself (pairs, faults, length). This
starts where that stops.

Two halves, the same split the Ethernet Tester uses:

  * This file runs as the ordinary user and draws the screen. The router, DNS and
    internet checks run here, because ordinary sockets are enough for them.
  * HELPER below runs as root through "sudo -n", for the two jobs that need to
    read and write whole Ethernet frames: the DHCP question and listening for the
    switch. It prints one line of JSON per result and exits.

The DHCP check only asks. It sends a DISCOVER and reads the OFFERs, and never
sends the REQUEST that would take a lease, so it changes nothing on the network
and does not disturb the address the port already has.

While it listens the helper also asks two questions of its own, both of the kind
any computer sends on plugging in: a Router Solicitation, which an IPv6 router
answers with what it offers, and an EAPOL-Start, which a port that wants a login
(802.1X) answers with a request for one. That request is the usual reason for a
link that is up and a DHCP server that says nothing.

Three outside services are used, one request each per run: 1.1.1.1 for the
internet check and the public address, and Google's connectivity check
(connectivitycheck.gstatic.com), the page Android uses to spot a sign-in page.

The switch announces itself with LLDP (most vendors, every 30 seconds by default)
or CDP (Cisco, every 60). The helper listens for LISTEN seconds and reports the
first one it hears. An unmanaged switch says nothing.

The trace needs no root. It sends an echo with a time-to-live of 1, then 2, and so
on. Each router on the way takes one off, and the one that reaches zero discards
the echo and says so, which names it. Asking the socket to report those errors
(IP_RECVERR) is what lets an ordinary user hear them.

Every check is tied to the chosen port itself (SO_BINDTODEVICE), not only to its
address. With both ports cabled, the system would otherwise send everything out
of whichever port its own routing prefers, and a test of eth1 could quietly be
answered through eth0.

The echo code follows the stock Ping app in Flipper Devices' flipctl-apps (MIT),
and the helper pattern follows their Ethernet Tester.
"""
import asyncio
import csv
import fcntl
import io
import json
import os
import pathlib
import queue
import re
import select
import socket
import ssl
import struct
import subprocess
import threading
import time

try:
    import flipctl
except ImportError:                      # lets the file be imported for testing
    flipctl = None

VERSION = "0.6.1"
LISTEN = 35          # seconds to listen for the switch, tagged VLANs and IPv6
REPORTS = pathlib.Path.home() / "jacktest"      # where Save keeps its file
LOG_NAME = "jacktest.csv"
# One line per Save, always these columns in this order. Up to three DNS servers
# are checked, so each has its own pair of columns. A detail with no fixed count
# (two DHCP servers, a list of hops) shares one cell.
COLUMNS = ["Date", "Time", "Port", "Link", "Address",
           "DHCP servers", "DHCP server", "Offered", "Port login",
           "Router", "Router reply", "DNS 1", "DNS 1 reply", "DNS 2", "DNS 2 reply",
           "DNS 3", "DNS 3 reply", "Internet", "Public IP", "Internet reply",
           "Switch", "Switch port", "VLAN", "Switch IP", "Switch model", "Switch heard by",
           "IPv6 prefix", "IPv6 router", "IPv6 internet", "VLANs seen",
           "Path", "Hops", "App version"]
OUTSIDE6 = "2606:4700:4700::1111"        # 1.1.1.1's IPv6 address
# A page that answers 204 and nothing else. Anything but 204 back from it means
# something on the network answered in its place: a sign-in page.
CHECK_HOST, CHECK_PATH = "connectivitycheck.gstatic.com", "/generate_204"
LOOKUP = "example.com"                   # the name each DNS server is asked for
OUTSIDE = ("1.1.1.1", "8.8.8.8")         # tried in turn for the internet check
MAX_HOPS = 20                            # the trace gives up after this many routers
QUIET_HOPS = 4                           # or after this many in a row say nothing
IP_RECVERR = getattr(socket, "IP_RECVERR", 11)
# The kernel names the Flipper One's ports end0 and end1; the panel and the LEDs
# call them eth0 and eth1, so that is what is shown.
PANEL_NAMES = {"end0": "eth0", "end1": "eth1"}
# Both built-in ports are always offered, cable or no cable, so the choice is
# always there to make. One the system does not have reads "not present".
BUILT_IN = (("end0", "eth0"), ("end1", "eth1"))      # kernel name, panel name
VALUE_CHARS = 24                         # longest value a row shows before "..."
# Maker names come from Network Device Scanner's table when it is installed: the
# same file, looked for beside this app and then where that app keeps its own.
OUI_FILE = "netscan.oui.txt"
OUI_PLACES = (pathlib.Path(__file__).resolve().with_name(OUI_FILE),
              pathlib.Path.home() / ".config" / "netscan" / OUI_FILE)
_vendors: dict[str, str] | None = None

# Runs as root, once per test. Fed to python on stdin, as the Ethernet Tester does,
# so sudo does not log the whole script on every run. Standard library only.
HELPER = r'''
import json, os, select, socket, struct, sys, time

port, listen = sys.argv[1], float(sys.argv[2])
OUTGOING = 4                             # a frame this machine sent, seen on its way out
COOKIE = bytes([99, 130, 83, 99])        # marks the start of DHCP options
GROUPS = ("0180c200000e", "0180c2000003", "0180c2000000", "01000ccccccc")


def say(**fields):
    try:
        print(json.dumps(fields), flush=True)
    except OSError:                      # the app has gone
        os._exit(0)


def ip(b):
    return ".".join(str(x) for x in b)


def mac(b):
    return ":".join("%02x" % x for x in b)


def text(b):
    return b.split(b"\0")[0].decode("utf-8", "replace").strip()


def checksum(data):
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


def payload(frame):
    """(EtherType or length, where the payload starts), past any VLAN tags."""
    at = 12
    kind = struct.unpack_from("!H", frame, at)[0]
    while kind in (0x8100, 0x88A8) and len(frame) >= at + 6:
        at += 4
        kind = struct.unpack_from("!H", frame, at)[0]
    return kind, at + 2


def discover(me, xid):
    # Type 53 = DISCOVER. Option 55 asks for mask, router, DNS, domain, lease, server.
    options = bytes([53, 1, 1, 55, 6, 1, 3, 6, 15, 51, 54, 255])
    # Flag 0x8000 asks for the reply to be broadcast, since this port may have no
    # address for a unicast reply to reach.
    bootp = struct.pack("!BBBBIHH16s16s192s4s", 1, 1, 6, 0, xid, 0, 0x8000,
                        b"", me, b"", COOKIE) + options
    bootp = bootp.ljust(300, b"\0")
    udp = struct.pack("!HHHH", 68, 67, 8 + len(bootp), 0) + bootp
    head = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0,
                       b"\0" * 4, b"\xff" * 4)
    head = head[:10] + struct.pack("!H", checksum(head)) + head[12:]
    return b"\xff" * 6 + me + b"\x08\x00" + head + udp


def offer(frame, xid):
    """The OFFER in this frame, if it is one and answers our DISCOVER."""
    kind, at = payload(frame)
    if kind != 0x0800 or len(frame) < at + 20 or frame[at + 9] != 17:
        return None
    udp = at + (frame[at] & 15) * 4
    b = udp + 8
    if len(frame) < b + 240 or struct.unpack_from("!H", frame, udp + 2)[0] != 68:
        return None
    if frame[b] != 2 or struct.unpack_from("!I", frame, b + 4)[0] != xid:
        return None
    if frame[b + 236:b + 240] != COOKIE:
        return None
    found = {"offered": ip(frame[b + 16:b + 20]), "mac": mac(frame[6:12])}
    message = None
    i = b + 240
    while i < len(frame) and frame[i] != 255:
        if frame[i] == 0:
            i += 1
            continue
        if i + 1 >= len(frame):
            break
        code, n = frame[i], frame[i + 1]
        v = frame[i + 2:i + 2 + n]
        i += 2 + n
        if code == 53 and n == 1:
            message = v[0]
        elif code == 54 and n == 4:
            found["server"] = ip(v)
        elif code == 1 and n == 4:
            found["mask"] = ip(v)
        elif code == 3 and n >= 4:
            found["router"] = ip(v[:4])
        elif code == 6:
            found["dns"] = [ip(v[j:j + 4]) for j in range(0, n - n % 4, 4)]
        elif code == 51 and n == 4:
            found["lease"] = struct.unpack("!I", v)[0]
        elif code == 15:
            found["domain"] = text(v)
    if message != 2:
        return None
    found.setdefault("server", ip(frame[at + 12:at + 16]))
    return found


def dhcp():
    with open("/sys/class/net/%s/address" % port) as f:
        me = bytes.fromhex(f.read().strip().replace(":", ""))
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0800))
    s.bind((port, 0))
    xid = int.from_bytes(os.urandom(4), "big")
    seen = {}
    end = time.monotonic() + 3.0
    sent, again = 0, 0.0
    while time.monotonic() < end:
        now = time.monotonic()
        if sent < 2 and now >= again:    # twice: a port that just came up drops the first
            s.send(discover(me, xid))
            sent, again = sent + 1, now + 1.0
        if not select.select([s], [], [], 0.2)[0]:
            continue
        frame, where = s.recvfrom(2048)
        if where[2] == OUTGOING:
            continue
        got = offer(frame, xid)
        if got:
            seen.setdefault((got["server"], got["mac"]), got)
    s.close()
    say(offers=list(seen.values()))


def lldp(frame, at):
    out = {"via": "LLDP"}
    while at + 2 <= len(frame):
        head = struct.unpack_from("!H", frame, at)[0]
        kind, n = head >> 9, head & 511
        v = frame[at + 2:at + 2 + n]
        at += 2 + n
        if kind == 0:
            break
        if kind == 1 and n > 1:
            out["chassis"] = mac(v[1:]) if v[0] == 4 and n == 7 else text(v[1:])
        elif kind == 2 and n > 1:
            out["port"] = mac(v[1:]) if v[0] == 3 and n == 7 else text(v[1:])
        elif kind == 4:
            out["port_note"] = text(v)
        elif kind == 5:
            out["name"] = text(v)
        elif kind == 6:
            out["model"] = text(v)
        elif kind == 8 and n >= 6 and v[0] == 5 and v[1] == 1:
            out["address"] = ip(v[2:6])
        elif kind == 127 and n >= 6 and v[:4] == b"\x00\x80\xc2\x01":
            out["vlan"] = struct.unpack("!H", v[4:6])[0]
    return out


def cdp(frame, at):
    if frame[at:at + 8] != b"\xaa\xaa\x03\x00\x00\x0c\x20\x00":
        return None
    out = {"via": "CDP"}
    at += 12
    while at + 4 <= len(frame):
        kind, n = struct.unpack_from("!HH", frame, at)
        if n < 4:
            break
        v = frame[at + 4:at + n]
        at += n
        if kind == 1:
            out["name"] = text(v)
        elif kind == 3:
            out["port"] = text(v)
        elif kind == 6:
            out["model"] = text(v)
        elif kind == 10 and len(v) >= 2:
            out["vlan"] = struct.unpack("!H", v[:2])[0]
    return out


def link_local():
    """This port's own IPv6 link-local address, the one a solicitation is sent from."""
    try:
        with open("/proc/net/if_inet6") as f:
            for line in f:
                p = line.split()
                if len(p) >= 6 and p[5] == port and p[3] == "20":
                    return bytes.fromhex(p[0])
    except OSError:
        pass
    return None


def solicit(me, source):
    """A Router Solicitation: the question an IPv6 router answers with its offer."""
    everyone = bytes.fromhex("ff020000000000000000000000000002")    # all routers
    icmp = struct.pack("!BBHI", 133, 0, 0, 0) + b"\x01\x01" + me
    pseudo = source + everyone + struct.pack("!I3xB", len(icmp), 58)
    icmp = icmp[:2] + struct.pack("!H", checksum(pseudo + icmp)) + icmp[4:]
    head = struct.pack("!IHBB", 0x60000000, len(icmp), 58, 255) + source + everyone
    return bytes.fromhex("333300000002") + me + b"\x86\xdd" + head + icmp


def advert(frame, at):
    """What a Router Advertisement in this frame offers, if it is one."""
    if len(frame) < at + 56 or frame[at + 6] != 58 or frame[at + 40] != 134:
        return None
    six = lambda b: socket.inet_ntop(socket.AF_INET6, bytes(b))
    out = {"router": six(frame[at + 8:at + 24]), "managed": bool(frame[at + 45] & 0x80),
           "prefixes": [], "dns": []}
    i = at + 56
    while i + 8 <= len(frame):
        kind, n = frame[i], frame[i + 1] * 8
        if n == 0:
            break
        v = frame[i:i + n]
        i += n
        if kind == 3 and len(v) >= 32:
            out["prefixes"].append("%s/%d" % (six(v[16:32]), v[2]))
        elif kind == 25 and len(v) >= 24:
            out["dns"] += [six(v[j:j + 16]) for j in range(8, len(v) - 15, 16)]
    return out


def tag_of(frame, extra):
    """The VLAN a frame arrived tagged for, or 0. The kernel lifts the tag out of
    the frame and hands it over beside it, so that is where to look first."""
    for level, kind, data in extra:
        if level == 263 and kind == 8 and len(data) >= 20:       # PACKET_AUXDATA
            tci = struct.unpack_from("H", data, 16)[0]
            if tci & 0x0FFF:
                return tci & 0x0FFF
    if len(frame) >= 16 and frame[12:14] in (b"\x81\x00", b"\x88\xa8"):
        return struct.unpack_from("!H", frame, 14)[0] & 0x0FFF
    return 0


def neighbour():
    with open("/sys/class/net/%s/address" % port) as f:
        me = bytes.fromhex(f.read().strip().replace(":", ""))
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
    s.bind((port, 0))
    index = socket.if_nametoindex(port)
    for group in GROUPS:                 # ask the port to pass these group addresses up
        try:
            s.setsockopt(263, 1, struct.pack("iHH8s", index, 0, 6, bytes.fromhex(group)))
        except OSError:
            pass
    for option in ((1, struct.pack("iHH8s", index, 1, 0, b"")),    # hear every frame, so
                   (8, 1)):                                        # tagged ones, and their tags
        try:
            s.setsockopt(263, *option)
        except OSError:
            pass
    try:                                 # EAPOL-Start: "is a login wanted on this port?"
        s.send(bytes.fromhex("0180c2000003") + me + b"\x88\x8e\x01\x01\x00\x00")
        source = link_local()
        if source:
            s.send(solicit(me, source))
    except OSError:
        pass
    switch = login = False
    six = None
    tags = set()
    end = time.monotonic() + listen
    while time.monotonic() < end:
        if not select.select([s], [], [], 0.5)[0]:
            continue
        frame, extra, _, where = s.recvmsg(4096, 128)
        if where[2] == OUTGOING or len(frame) < 16:
            continue
        tag = tag_of(frame, extra)
        if tag and tag not in tags and len(tags) < 64:
            tags.add(tag)
            say(vlans=sorted(tags))
        kind, at = payload(frame)
        if kind == 0x888E:
            # Type 0 is the switch's side of a login (an EAP packet). A Start, type
            # 1, is only ever a device asking, this one included.
            if not login and len(frame) > at + 1 and frame[at + 1] == 0 and frame[6:12] != me:
                login = True
                say(login=True)
        elif kind == 0x86DD and six is None:
            six = advert(frame, at)
            if six:
                say(ipv6=six)
        elif not switch:
            found = None
            if kind == 0x88CC:
                found = lldp(frame, at)
            elif kind <= 1500 and frame[:6] == bytes.fromhex(GROUPS[3]):
                found = cdp(frame, at)
            if found:
                switch = True
                found["mac"] = mac(frame[6:12])
                say(switch=found)
    if not switch:
        say(switch=None)
    if six is None:
        say(ipv6=None)


say(step="dhcp")
try:
    dhcp()
except OSError as e:
    say(offers=[], dhcp_error=e.strerror or str(e))
if listen > 0:
    say(step="listen")
    try:
        neighbour()
    except OSError as e:
        say(switch=None, ipv6=None, listen_error=e.strerror or str(e))
'''


# ---------------------------------------------------------------- reading the port

def wired() -> list[str]:
    """Wired adapters, by name: Ethernet type, not wireless, backed by a device."""
    real, any_ether = [], []
    for path in sorted(pathlib.Path("/sys/class/net").iterdir()):
        if path.name == "lo" or (path / "wireless").exists():
            continue
        try:
            if (path / "type").read_text().strip() != "1":
                continue
        except OSError:
            continue
        any_ether.append(path.name)
        if (path / "device").exists():
            real.append(path.name)
    present = real or any_ether
    ports = [kernel if kernel in present else panel for kernel, panel in BUILT_IN]
    return ports + [name for name in present if name not in ports]


def has_link(port: str) -> bool:
    """Whether there is anything on the end of the cable to test."""
    try:
        return (pathlib.Path("/sys/class/net") / port / "carrier").read_text().strip() == "1"
    except OSError:                      # no such port, or one that is switched off
        return False


def link(port: str) -> str:
    base = pathlib.Path("/sys/class/net") / port

    def read(name: str) -> str:
        try:
            return (base / name).read_text().strip()
        except OSError:                  # speed and duplex refuse to be read with no link
            return ""

    if not base.exists():
        return "not present"
    if read("carrier") != "1":
        return "down"
    speed, duplex = read("speed"), read("duplex")
    if not speed.isdigit() or not int(speed):
        return "up"                      # a virtual port reports no speed
    rate = f"{int(speed) / 1000:g}Gbps" if int(speed) >= 1000 else f"{speed}Mbps"
    return f"{rate} {duplex}" if duplex in ("full", "half") else rate


def link_warning(shown: str) -> tuple[str, str] | None:
    """A (label, advice) row for a link that came up worse than a wired port should."""
    if shown.endswith(" half"):          # half duplex today is a mismatch, not a choice
        return "Half duplex", "check port setting"
    if shown.split()[0].endswith("Mbps"):   # gigabit needs all four pairs; two give 100
        return "Slow link", "check cable pairs"
    return None


def address(port: str) -> tuple[str, int] | None:
    """The port's own (address, prefix length), or None when it has none."""
    request = struct.pack("256s", port.encode()[:15])
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            ip = socket.inet_ntoa(fcntl.ioctl(s, 0x8915, request)[20:24])    # SIOCGIFADDR
            mask = fcntl.ioctl(s, 0x891B, request)[20:24]                    # SIOCGIFNETMASK
        except OSError:
            return None
    return ip, bits(mask)


def bits(mask: bytes | str | None) -> int:
    if not mask:
        return 0
    if isinstance(mask, str):
        mask = socket.inet_aton(mask)
    return bin(int.from_bytes(mask, "big")).count("1")


def route_gateway(port: str) -> str | None:
    """The default gateway the system is using through this port, if it has one."""
    try:
        lines = pathlib.Path("/proc/net/route").read_text().splitlines()[1:]
    except OSError:
        return None
    for line in lines:
        f = line.split()
        if len(f) > 3 and f[0] == port and f[1] == "00000000" and int(f[3], 16) & 2:
            return socket.inet_ntoa(struct.pack("<I", int(f[2], 16)))
    return None


def resolvers() -> list[str]:
    found = []
    try:
        for line in pathlib.Path("/etc/resolv.conf").read_text().splitlines():
            f = line.split()
            if len(f) > 1 and f[0] == "nameserver" and ":" not in f[1]:
                found.append(f[1])
    except OSError:
        pass
    return found


def vendor_of(mac: str) -> str:
    """The maker a MAC's first three bytes are registered to, or nothing. The table
    is read once, the first time it is wanted. No table, no answer."""
    global _vendors
    if _vendors is None:
        _vendors = {}
        for path in OUI_PLACES:
            try:
                table = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in table.splitlines():
                prefix, tab, name = line.partition("\t")
                if tab and not line.startswith("#"):
                    _vendors[prefix.strip().upper()] = name.strip()
            break
    return _vendors.get(mac.replace(":", "").upper()[:6], "")


def mac_of(ip: str, port: str) -> str:
    """The hardware address the system has learned for a neighbour on this port."""
    try:
        lines = pathlib.Path("/proc/net/arp").read_text().splitlines()[1:]
    except OSError:
        return ""
    for line in lines:
        f = line.split()
        if len(f) > 5 and f[0] == ip and f[5] == port and int(f[2], 16) & 2:
            return f[3]
    return ""


# ------------------------------------------------- the checks that need no root

def checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


def tie(s: socket.socket, port: str, source: str) -> None:
    """Make this socket use the port under test and nothing else. Naming the port
    is what decides where traffic leaves; the address alone does not, since the
    system picks the way out by destination. An ordinary user may do this on any
    recent kernel; where it is refused, the address still goes on."""
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, port.encode() + b"\0")
    except OSError:
        pass
    s.bind((source, 0))


def ping(ip: str, source: str, port: str, tries: int = 3, wait: float = 1.0) -> float | None:
    """Milliseconds to the first echo reply through `port`, or None."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP) as s:
            tie(s, port, source)
            s.settimeout(wait)
            for seq in range(tries):
                echo = struct.pack("!BBHHH", 8, 0, 0, 0, seq) + b"jacktest"
                echo = echo[:2] + struct.pack("!H", checksum(echo)) + echo[4:]
                start = time.monotonic()
                try:
                    s.sendto(echo, (ip, 0))
                    while True:
                        data, who = s.recvfrom(256)
                        if who[0] == ip and data[:1] == b"\0":
                            return (time.monotonic() - start) * 1000
                except OSError:          # a timeout, or the network refusing: try again
                    continue
    except OSError:
        pass
    return None


def dns_query(server: str, name: str, source: str, port: str,
              wait: float = 2.0) -> tuple[float, int, list[str]] | None:
    """(milliseconds, error code, addresses) from one DNS server, or None when it
    says nothing."""
    ident = os.urandom(2)
    labels = b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
    query = ident + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00" + labels + b"\0\x00\x01\x00\x01"

    def past_name(data: bytes, i: int) -> int:
        while i < len(data):
            if data[i] == 0:
                return i + 1
            if data[i] & 0xC0:           # a pointer back to a name already given
                return i + 2
            i += data[i] + 1
        return i

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            if not server.startswith("127."):   # a resolver on this machine is not on the port
                tie(s, port, source)
            s.settimeout(wait)
            start = time.monotonic()
            s.sendto(query, (server, 53))
            while True:
                data, _ = s.recvfrom(1024)
                if data[:2] != ident or len(data) < 12:
                    continue
                took = (time.monotonic() - start) * 1000
                found = []
                try:
                    i = past_name(data, 12) + 4
                    for _ in range(struct.unpack("!H", data[6:8])[0]):
                        i = past_name(data, i)
                        kind, _, _, n = struct.unpack_from("!HHIH", data, i)
                        i += 10
                        if kind == 1 and n == 4:
                            found.append(socket.inet_ntoa(data[i:i + 4]))
                        i += n
                except struct.error:     # a reply cut short still counts as a reply
                    pass
                return took, data[3] & 15, found
    except OSError:
        return None


def ask_dns(server: str, source: str, port: str) -> tuple[float, str] | None:
    """(milliseconds, verdict) from one DNS server, or None when it says nothing."""
    got = dns_query(server, LOOKUP, source, port)
    if got is None:
        return None
    took, code, found = got
    return took, f"error {code}" if code else "" if found else "no answer"


def http_get(address: str, number: int, host: str, path: str, source: str, port: str,
             secure: str = "", wait: float = 3.0) -> tuple[int, str] | None:
    """(status, everything after the status line) for one web request made through
    `port`, or None. `secure` is "" for plain, "checked" for TLS that must prove
    who it is, and "any" for TLS that need not."""
    data = b""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw:
            tie(raw, port, source)
            raw.settimeout(wait)
            raw.connect((address, number))
            s = raw
            if secure:
                context = ssl.create_default_context()
                if secure == "any":
                    context.check_hostname = False
                    context.verify_mode = ssl.CERT_NONE
                s = context.wrap_socket(raw, server_hostname=host)
            s.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: jacktest\r\n"
                      f"Accept: */*\r\nConnection: close\r\n\r\n".encode())
            while len(data) < 8192:
                part = s.recv(4096)
                if not part:
                    break
                data += part
    except (OSError, ValueError):        # a timeout after some data still leaves the data
        pass
    head, _, rest = data.decode("latin-1").partition("\r\n")
    f = head.split()
    if len(f) < 2 or not f[0].startswith("HTTP/") or not f[1].isdigit():
        return None
    return int(f[1]), rest


def sign_in_page(servers: list[str], source: str, port: str) -> bool | None:
    """Whether a sign-in page is answering in place of the web. None: could not tell."""
    for server in servers:
        got = dns_query(server, CHECK_HOST, source, port)
        if got and got[2]:
            reply = http_get(got[2][0], 80, CHECK_HOST, CHECK_PATH, source, port)
            return None if reply is None else reply[0] != 204
    return None


def public_ip(source: str, port: str) -> str:
    """The address the outside sees this port's traffic come from, or nothing.
    1.1.1.1 reports it back. The answer is only ever read as an address, so a
    copy of Python with no list of trusted certificates may still ask."""
    for secure in ("checked", "any"):
        reply = http_get(OUTSIDE[0], 443, OUTSIDE[0], "/cdn-cgi/trace", source, port, secure)
        if reply and reply[0] == 200:
            found = re.search(r"^ip=(\d{1,3}(?:\.\d{1,3}){3})\s*$", reply[1], re.M)
            if found:
                return found.group(1)
    return ""


def global_v6(port: str) -> str:
    """An IPv6 address of this port's that the outside could answer, or nothing."""
    try:
        for line in pathlib.Path("/proc/net/if_inet6").read_text().splitlines():
            f = line.split()
            if len(f) >= 6 and f[5] == port and f[3] == "00":
                return socket.inet_ntop(socket.AF_INET6, bytes.fromhex(f[0]))
    except OSError:
        pass
    return ""


def reach6(source: str, port: str, wait: float = 3.0) -> float | None:
    """Milliseconds to open a connection to the outside over IPv6, or None."""
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, port.encode() + b"\0")
            except OSError:
                pass
            s.bind((source, 0))
            s.settimeout(wait)
            start = time.monotonic()
            s.connect((OUTSIDE6, 443))
            return (time.monotonic() - start) * 1000
    except OSError:
        return None


def probe(target: str, ttl: int, source: str, port: str, wait: float = 1.0) -> tuple[str, float, str] | None:
    """Who answers an echo that is allowed `ttl` routers: (address, milliseconds,
    kind), or None when nobody does. Kind is "hop" for a router on the way, "end"
    for the target itself, and "blocked" for a router that refuses to pass it on."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP) as s:
            tie(s, port, source)
            s.setsockopt(socket.SOL_IP, socket.IP_TTL, ttl)
            s.setsockopt(socket.SOL_IP, IP_RECVERR, 1)
            echo = struct.pack("!BBHHH", 8, 0, 0, 0, ttl) + b"jacktest"
            echo = echo[:2] + struct.pack("!H", checksum(echo)) + echo[4:]
            waiter = select.poll()
            waiter.register(s, select.POLLIN)    # errors are reported whatever is asked for
            start = time.monotonic()
            s.sendto(echo, (target, 0))
            while (left := start + wait - time.monotonic()) > 0:
                for _, event in waiter.poll(left * 1000):
                    took = (time.monotonic() - start) * 1000
                    if event & select.POLLERR:
                        # A router's complaint arrives beside the data, as a
                        # sock_extended_err (16 bytes) and then who sent it.
                        _, extra, _, _ = s.recvmsg(256, 256, socket.MSG_ERRQUEUE)
                        for level, kind, data in extra:
                            if level != socket.SOL_IP or kind != IP_RECVERR or len(data) < 24:
                                continue
                            origin, icmp_type = data[4], data[5]
                            if origin == 2:      # it came from the network, as ICMP
                                who = socket.inet_ntoa(data[20:24])
                                return who, took, "hop" if icmp_type == 11 else "blocked"
                        time.sleep(0.02)
                    elif event & select.POLLIN:
                        data, who = s.recvfrom(256)
                        if data[:1] == b"\0":
                            return who[0], took, "end"
    except OSError:
        pass
    return None


def reach(source: str, port: str, wait: float = 3.0) -> float | None:
    """Milliseconds to open a connection to the outside through `port`, or None."""
    for host in OUTSIDE:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                tie(s, port, source)
                s.settimeout(wait)
                start = time.monotonic()
                s.connect((host, 443))
                return (time.monotonic() - start) * 1000
        except OSError:
            continue
    return None


# ------------------------------------------------------------------- showing it

def ms(value: float) -> str:
    return "<1ms" if value < 1 else f"{value:.0f}ms"


def fit(value: str, room: int = VALUE_CHARS) -> str:
    return value if len(value) <= room else value[:room - 3] + "..."


# The results sit in three columns: what was checked, who answered, and how fast.
# A row only has a left and a right side, so the middle column is made by padding
# the label with spaces out to one position. The row font is not fixed width: a
# space is 6 pixels, and these labels were measured on the panel. Six-pixel steps
# cannot land every label on the same pixel, so the column is true to within two.
LABEL_PIXELS = {"DHCP server": 69, "Router": 34, "DNS": 22, "Internet": 42}
COLUMN, SPACE = 82, 6


def cell(label: str, middle: str) -> str:
    """The label and the middle column's value, as one left-hand side."""
    return label + " " * round((COLUMN - LABEL_PIXELS[label]) / SPACE) + middle


def panel_name(port: str) -> str:
    return PANEL_NAMES.get(port, port)


class Tracer:
    """The route out from one port, a hop at a time."""

    def __init__(self) -> None:
        self.run_id = 0
        self.lines: queue.Queue = queue.Queue()
        self.halt = threading.Event()
        self.kept: dict[str, tuple[list, str]] = {}      # each port's last path
        self.clear()

    def open(self, port: str) -> None:
        """Show `port`'s path: the one traced before if there is one, else a new one."""
        if port == self.port:
            return
        if self.port:                    # put the one on show away first
            self.kept[self.port] = (list(self.hops), "stopped" if self.busy else self.result)
        if port in self.kept:
            self.clear()
            self.port = port
            self.hops, self.result = self.kept[port]
        else:
            self.run(port)

    def found(self, port: str) -> tuple[list, str]:
        """(hops, result) for `port`, whether or not it is the path on show."""
        if port == self.port:
            return self.hops, self.result
        return self.kept.get(port, ([], ""))

    def clear(self) -> None:
        self.halt.set()                  # a trace still going is told to give up
        self.run_id += 1
        self.port = self.result = ""
        self.hops: list[tuple[int, str, float]] = []
        self.busy = False

    def run(self, port: str) -> None:
        if self.busy or not port:
            return
        self.clear()
        self.port, self.busy = port, True
        self.halt = threading.Event()
        threading.Thread(target=self.trace, args=(port, self.run_id, self.halt),
                         daemon=True).start()

    def stop(self) -> None:
        self.halt.set()

    def trace(self, port: str, run: int, halt: threading.Event) -> None:
        def put(**fields) -> None:
            self.lines.put((run, fields))

        try:
            here = address(port)
            if here is None:
                put(result="no address")
                return
            quiet = 0
            for ttl in range(1, MAX_HOPS + 1):
                if halt.is_set():
                    put(result="stopped")
                    return
                # One retry: routers limit how often they send these replies.
                got = probe(OUTSIDE[0], ttl, here[0], port) or probe(OUTSIDE[0], ttl, here[0], port)
                if got is None:
                    quiet += 1
                    put(hop=(ttl, "", 0.0))
                    if quiet >= QUIET_HOPS:
                        last = ttl - quiet
                        put(result=f"no reply past hop {last}" if last else "no replies", trim=quiet)
                        return
                    continue
                quiet = 0
                who, took, kind = got
                put(hop=(ttl, who, took))
                if kind == "end":
                    put(result=f"reached in {ttl} hop{'' if ttl == 1 else 's'}")
                    return
                if kind == "blocked":
                    put(result=f"blocked at hop {ttl}")
                    return
            put(result=f"not reached in {MAX_HOPS}")
        finally:
            put(done=True)

    def take(self) -> bool:
        changed = False
        while True:
            try:
                run, said = self.lines.get_nowait()
            except queue.Empty:
                return changed
            if run != self.run_id:
                continue
            changed = True
            if "hop" in said:
                self.hops.append(tuple(said["hop"]))
            if "result" in said:
                self.result = said["result"]
            if said.get("trim"):         # the silence at the end is the result, not hops
                del self.hops[-said["trim"]:]
            if said.get("done"):
                self.busy = False

    def rows(self) -> list[dict]:
        rows = [
            flipctl.pair("Path to", OUTSIDE[0]),
            flipctl.pair("Result", self.result or ("tracing" if self.busy else "-")),
            flipctl.rule(),
        ]
        for number, who, took in self.hops:
            if who:
                rows.append(flipctl.pair(str(number), f"{who}  {ms(took)}"))
            else:
                rows.append(flipctl.pair(str(number), "no reply", dim=True))
        return rows


class Tester:
    FIXED = ("ports", "choice", "lines", "helper", "kept")      # not part of a result

    def __init__(self) -> None:
        self.ports = wired()
        self.choice = 0
        self.run_id = 0
        self.lines: queue.Queue = queue.Queue()
        self.helper: subprocess.Popen | None = None
        self.kept: dict[str, dict] = {}          # each port's last result
        self.clear()

    def clear(self) -> None:
        self.run_id += 1                 # anything still arriving from before is dropped
        self.saved_at = 0.0
        self.ran = self.stopped = self.heard = False
        self.problem = self.saved = ""
        self.offers: list[dict] | None = None
        self.dhcp_error = self.listen_error = ""
        self.router = self.internet = self.v6_internet = "-"    # a verdict, or a time
        self.router_ip = self.router_mac = self.internet_ms = self.public_ip = ""
        self.dns: list[tuple[str, str]] | None = None
        self.switch: dict | None | bool = False     # False: not known yet
        self.ipv6: dict | None | bool = False
        self.vlans: list[int] = []
        self.login = False
        self.listening_since = 0.0
        self.layer3_busy = self.layer3_started = self.v6_busy = False

    @property
    def port(self) -> str:
        return self.ports[self.choice] if self.ports else ""

    @property
    def running(self) -> bool:
        return self.helper is not None or self.layer3_busy or self.v6_busy

    @property
    def usable(self) -> bool:
        return bool(self.port) and has_link(self.port)

    @property
    def can_save(self) -> bool:
        return self.ran and not self.running

    def choose(self, step: int) -> None:
        if self.running or not self.ports:
            return
        new = (self.choice + step) % len(self.ports)     # round and round, either way
        if new == self.choice:
            return
        # Everything clear() sets is the result; it is put away under the port's
        # name and brought back when the port is chosen again.
        result = {name: value for name, value in vars(self).items() if name not in self.FIXED}
        self.kept[self.port] = result
        self.choice = new
        self.clear()
        for name, value in self.kept.get(self.port, {}).items():
            if name != "run_id":
                setattr(self, name, value)

    def run(self) -> None:
        if self.running or not self.usable:
            return
        self.clear()
        self.ran = True
        args = ["python3", "-", self.port, str(LISTEN)]
        if os.geteuid():
            args = ["sudo", "-n", *args]         # -n: fail at once instead of asking
        try:
            self.helper = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True,
            )
        except OSError as e:
            self.problem = f"failed: {e.strerror or e}"
            self.unanswered()
            self.start_layer3([])
            return
        try:
            self.helper.stdin.write(HELPER)
            self.helper.stdin.close()
        except OSError:
            pass
        threading.Thread(target=self.read, args=(self.helper, self.run_id), daemon=True).start()

    def read(self, helper: subprocess.Popen, run: int) -> None:
        for line in helper.stdout:
            self.lines.put((run, line))
        self.lines.put((run, None))

    def stop(self) -> None:
        self.stopped = self.ran and self.running
        if self.helper is not None:
            self.helper.terminate()      # nothing here is left half done by stopping

    def take(self) -> bool:
        """Apply whatever has arrived since the last look; True if anything did."""
        changed = False
        while True:
            try:
                run, said = self.lines.get_nowait()
            except queue.Empty:
                return changed
            if run != self.run_id:
                continue
            changed = True
            if said is None:
                self.finish()
            elif isinstance(said, dict):
                self.hear(said)
            else:
                try:
                    self.hear(json.loads(said))
                except ValueError:
                    pass

    def hear(self, said: dict) -> None:
        self.heard = True
        if said.get("step") == "listen":
            self.listening_since = time.monotonic()
        if "offers" in said:
            self.offers = said["offers"]
            self.dhcp_error = said.get("dhcp_error", "")
            self.start_layer3(self.offers)
        if "switch" in said:
            self.switch = said["switch"]
        if "listen_error" in said:
            self.listen_error = said["listen_error"]
        if "ipv6" in said:
            self.ipv6 = said["ipv6"]
            if self.ipv6:                # offered: see whether it gets anywhere
                self.v6_busy = True
                threading.Thread(target=self.check_v6, args=(self.port, self.run_id),
                                 daemon=True).start()
        if "vlans" in said:
            self.vlans = said["vlans"]
        if said.get("login"):
            self.login = True
        for name in ("router", "router_ip", "router_mac", "internet", "internet_ms",
                     "public_ip", "dns", "v6_internet"):
            if name in said:
                setattr(self, name, said[name])
        if said.get("layer3") == "done":
            self.layer3_busy = False
        if said.get("v6") == "done":
            self.v6_busy = False

    def finish(self) -> None:
        helper, self.helper = self.helper, None
        code = helper.wait() if helper else 0
        if not self.heard and not self.stopped:
            self.problem = "sudo refused" if code else "no result"
        self.unanswered()
        self.start_layer3([])            # the plain checks still run without the helper

    def unanswered(self) -> None:
        """Say why, in the rows the helper would have filled and did not."""
        why = "stopped" if self.stopped else "not checked"
        if self.offers is None:
            self.offers, self.dhcp_error = [], self.problem or why
        if self.switch is False:
            self.switch = None
            self.listen_error = self.listen_error or why
        if self.ipv6 is False:
            self.ipv6 = None
            self.listen_error = self.listen_error or why

    def start_layer3(self, offers: list[dict]) -> None:
        if self.layer3_started:
            return
        self.layer3_started = self.layer3_busy = True
        threading.Thread(target=self.layer3, args=(self.port, offers, self.run_id),
                         daemon=True).start()

    def layer3(self, port: str, offers: list[dict], run: int) -> None:
        def put(**fields) -> None:
            self.lines.put((run, fields))

        try:
            here = address(port)
            if here is None:
                put(router="no address", internet="no address", dns=[])
                return
            source = here[0]
            # What the system routes through is the truth; an offer is the fallback.
            target = route_gateway(port) or next((o["router"] for o in offers if o.get("router")), None)
            if target is None:
                put(router="none")
            else:
                took = ping(target, source, port)
                put(router=ms(took) if took is not None else "no reply",
                    router_ip=target, router_mac=mac_of(target, port))
            servers: list[str] = []
            for o in offers:
                servers += [d for d in o.get("dns", []) if d not in servers]
            servers = (servers or resolvers())[:3]
            results: list[tuple[str, str]] = []
            for server in servers:
                got = ask_dns(server, source, port)
                results.append((server, "no reply" if got is None else got[1] or ms(got[0])))
                put(dns=list(results))
            if not results:
                put(dns=[])
            took = reach(source, port)
            quick = ms(took) if took is not None else ""
            if took is not None:
                put(internet="ok", internet_ms=quick)
            if sign_in_page(servers, source, port):
                put(internet="sign-in page", internet_ms=quick)
            elif took is None:
                put(internet="unreachable")
            else:
                put(public_ip=public_ip(source, port))
        finally:
            put(layer3="done")

    def check_v6(self, port: str, run: int) -> None:
        def put(**fields) -> None:
            self.lines.put((run, fields))

        try:
            source = global_v6(port)
            if not source:               # offered, but this device has not taken it up
                put(v6_internet="no address")
                return
            took = reach6(source, port)
            put(v6_internet=f"ok  {ms(took)}" if took is not None else "unreachable")
        finally:
            put(v6="done")

    def pending(self, value: str) -> str:
        """A row with no answer yet says so while the checks are still going."""
        return "checking" if value == "-" and self.running else value

    def seconds_left(self) -> int | None:
        """How much longer the helper will listen, or None when it is not listening."""
        if self.helper is None or not self.listening_since:
            return None
        return max(0, int(LISTEN - (time.monotonic() - self.listening_since)))

    def table(self, whole: bool = False) -> list[tuple]:
        """Every row as (kind, left, right, dim). The screen and the saved report are
        both made from this, so they cannot disagree. `whole` keeps long values
        uncut, for the report, where there is room."""
        fit = (lambda value: value) if whole else globals()["fit"]
        port = self.port
        here = address(port)
        linked = link(port)
        left = self.seconds_left()
        waiting = "-" if left is None else f"listening {left}s"
        rows: list[tuple] = [("choice", "Port", panel_name(port), False),
                             ("pair", "Link", linked, False)]

        def add(label: str, value: str = "", dim: bool = False) -> None:
            rows.append(("pair", label, value, dim))

        def maker(mac: str) -> None:
            name = vendor_of(mac) if mac else ""
            if name:
                add("Vendor", fit(name), True)

        if warning := link_warning(linked):
            add(*warning, True)
        add("Address", here[0] if here else "none")
        rows.append(("rule", "", "", False))

        offers = self.offers
        if offers is None:
            add("DHCP server", "asking" if self.helper else "-")
        elif not offers:                 # a port that wants a login says nothing else
            add("DHCP server", "port wants login" if self.login else self.dhcp_error or "no offer")
        elif len(offers) == 1:
            o = offers[0]
            add(cell("DHCP server", o["server"]))
            if o["server"] != self.router_ip:    # the router's maker has its own row
                maker(o["mac"])
            offered = (o["offered"], bits(o.get("mask")))
            if here != offered:          # worth a row only when it is not what the port has
                add("Offered", f"{offered[0]}/{offered[1]}")
        else:                            # two servers on one network is the thing to catch
            add("DHCP", f"{len(offers)} servers!")
            for o in offers:
                add(cell("DHCP server", o["server"]))
                add("Server MAC", o["mac"], True)
                maker(o["mac"])
                add("Offered", f"{o['offered']}/{bits(o.get('mask'))}", True)
                if o.get("router"):
                    add("Its router", o["router"], True)
        if offers and self.login:        # let in all the same, by a fallback rule
            add("Port login", "asked for", True)

        if self.router_ip:
            add(cell("Router", self.router_ip), self.router)
        else:
            add("Router", self.pending(self.router))
        maker(self.router_mac)
        named = offers[0].get("router") if offers and len(offers) == 1 else None
        if named and self.router_ip and named != self.router_ip:
            add("DHCP names", named)     # the port is not using it
        if self.dns is None:
            add("DNS", self.pending("-"))
        elif not self.dns:
            add("DNS", "none")
        for server, verdict in self.dns or []:
            add(cell("DNS", server), verdict)
        if self.internet in ("ok", "sign-in page"):
            shown = self.public_ip or "ok" if self.internet == "ok" else self.internet
            add(cell("Internet", shown), self.internet_ms)
        else:
            add("Internet", self.pending(self.internet))

        if self.switch is False:
            add("Switch", waiting)
        elif self.switch is None:
            add("Switch", self.listen_error or "none heard")
        else:
            sw = self.switch
            add("Switch", fit(sw.get("name") or sw.get("chassis") or sw["mac"]))
            if sw.get("port"):
                add("Switch port", fit(sw["port"]))
            if sw.get("port_note") and sw["port_note"] != sw.get("port"):
                add("Port note", fit(sw["port_note"]), True)
            if sw.get("vlan"):
                add("VLAN", str(sw["vlan"]))
            if sw.get("address"):
                add("Switch IP", sw["address"], True)
            if sw.get("model"):
                add("Model", fit(sw["model"]), True)
            maker(sw["mac"])
            add("Heard by", sw["via"], True)

        if self.ipv6 is False:
            add("IPv6", waiting)
        elif self.ipv6 is None:
            add("IPv6", self.listen_error or "none offered")
        else:
            six = self.ipv6
            add("IPv6", fit(six["prefixes"][0]) if six["prefixes"] else "router only")
            for extra in six["prefixes"][1:3]:
                add("v6 prefix", fit(extra), True)
            add("v6 router", fit(six["router"]), True)
            if six["managed"]:
                add("v6 addresses", "by DHCPv6", True)
            add("v6 internet", self.pending(self.v6_internet))
        if self.vlans:                   # tagged traffic: this is a trunk port
            add("VLANs seen", fit(", ".join(str(v) for v in self.vlans)))
        if left is not None and self.switch is not False and self.ipv6 is not False:
            add("Listening", f"{left}s", True)       # for tagged VLANs, to the end
        if self.saved:
            add("Saved", self.saved, True)
        return rows

    def rows(self) -> list[dict]:
        if not self.ports:
            return [flipctl.pair("Port", "none found")]
        made = []
        for kind, left, right, dim in self.table():
            if kind == "choice":
                made.append(flipctl.choice(left, right))     # arrows both sides: it wraps
            elif kind == "rule":
                made.append(flipctl.rule())
            else:
                made.append(flipctl.pair(left, right, dim=dim))
        return made

    def record(self, tracer: "Tracer") -> dict[str, str]:
        """This result as one line for the log: a value for every column."""
        here = address(self.port)
        offers = self.offers or []
        sw = self.switch or {}
        six = self.ipv6 or {}
        hops, outcome = tracer.found(self.port)
        asked = (self.dns or []) + [("", "")] * 3
        return {
            "Date": time.strftime("%Y.%m.%d"),
            "Time": time.strftime("%H:%M:%S"),
            "Port": panel_name(self.port),
            "Link": link(self.port),
            "Address": here[0] if here else "none",
            "DHCP servers": str(len(offers)),
            "DHCP server": "; ".join(o["server"] for o in offers)
                           or ("port wants login" if self.login else self.dhcp_error or "no offer"),
            "Offered": "; ".join(f"{o['offered']}/{bits(o.get('mask'))}" for o in offers),
            "Port login": "asked for" if self.login else "",
            "Router": self.router_ip or self.router,
            "Router reply": self.router if self.router_ip else "",
            "DNS 1": asked[0][0], "DNS 1 reply": asked[0][1],
            "DNS 2": asked[1][0], "DNS 2 reply": asked[1][1],
            "DNS 3": asked[2][0], "DNS 3 reply": asked[2][1],
            "Internet": self.internet,
            "Public IP": self.public_ip,
            "Internet reply": self.internet_ms,
            "Switch": sw.get("name") or sw.get("chassis") or sw.get("mac")
                      or self.listen_error or "none heard",
            "Switch port": sw.get("port", ""),
            "VLAN": str(sw.get("vlan") or ""),
            "Switch IP": sw.get("address", ""),
            "Switch model": sw.get("model", ""),
            "Switch heard by": sw.get("via", ""),
            "IPv6 prefix": "; ".join(six.get("prefixes", []))
                           or ("router only" if six else self.listen_error or "none offered"),
            "IPv6 router": six.get("router", ""),
            "IPv6 internet": self.v6_internet if six else "",
            "VLANs seen": "; ".join(str(v) for v in self.vlans),
            "Path": outcome,
            # Each hop with its time, so a slow one shows as inside or outside the network.
            "Hops": " > ".join(f"{who} {ms(took)}" if who else "*" for _, who, took in hops),
            "App version": VERSION,
        }

    def save(self, tracer: "Tracer") -> None:
        """Add this result to the log as one line, making the log if there is none.
        Pressing again adds it again, but not more than once a second."""
        if not self.can_save or time.monotonic() - self.saved_at < 1:
            return
        self.saved_at = time.monotonic()

        def plain(value: str) -> str:
            # Names in here come off the network. A spreadsheet runs a cell that
            # starts like a formula, so one that does is marked as text.
            return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value

        path = REPORTS / LOG_NAME
        heading = io.StringIO()
        csv.writer(heading).writerow(COLUMNS)
        try:
            REPORTS.mkdir(parents=True, exist_ok=True)
            try:
                with open(path, newline="", encoding="utf-8") as f:
                    lines = f.read().splitlines()
            except FileNotFoundError:
                lines = []
            if lines and lines[0] != heading.getvalue().strip():
                # A log from a build with other columns: kept, under a name that says
                # what it is and when it was set aside.
                stem, dot, kind = LOG_NAME.rpartition(".")
                path.rename(REPORTS / f"{stem}-old_build_replaced_{time.strftime('%Y.%m.%d_%H%M%S')}{dot}{kind}")
                lines = []
            # The line this result lands on in the file, where the heading is line 1.
            number = len(lines) + 1 if lines else 2
            row = self.record(tracer)
            with open(path, "a", newline="", encoding="utf-8") as f:
                out = csv.DictWriter(f, fieldnames=COLUMNS)
                if not lines:
                    out.writeheader()
                out.writerow({name: plain(row.get(name, "")) for name in COLUMNS})
            self.saved = f"line {number}, {LOG_NAME}"
        except OSError as e:
            self.saved = f"failed: {e.strerror or e}"


def main() -> None:
    tester = Tester()
    tracer = Tracer()

    app = flipctl.Detail(
        rows=tester.rows,
        buttons=lambda: ["Close",
                         "" if not tester.can_save else "Saved" if tester.saved else "Save",
                         "", "Path" if tester.usable else "",
                         "Stop" if tester.running else "Run" if tester.usable else ""],
        on_close=tester.stop,
    )
    path = flipctl.Detail(
        rows=tracer.rows,
        buttons=lambda: ["Back", "", "", "", "Stop" if tracer.busy else "Run"],
        on_close=tester.stop,
    )
    showing = [app]

    def show(view) -> None:
        showing[0] = view
        view.show()

    @app.on_key
    def _(key):
        if key is flipctl.Key.RUN:
            tester.stop() if tester.running else tester.run()
        elif key in (flipctl.Key.LEFT, flipctl.Key.RIGHT):
            tester.choose(1 if key is flipctl.Key.RIGHT else -1)
        elif key is flipctl.Key.VIEW and tester.can_save:
            tester.save(tracer)
        elif key is flipctl.Key.EDIT and tester.usable:
            tracer.open(tester.port)     # this port's path: kept, or traced now
            show(path)
        else:
            return False                 # Up and Down scroll, Close closes
        return True

    @path.on_key
    def _(key):
        if key is flipctl.Key.RUN:
            tracer.stop() if tracer.busy else tracer.run(tester.port)
        elif key in (flipctl.Key.ESCAPE, flipctl.Key.BACK):
            show(app)                    # a trace under way carries on behind
        else:
            return False
        return True

    async def tick() -> None:
        """Results as they arrive, and the link and countdown once a second."""
        counted = 0
        while True:
            await asyncio.sleep(0.1)
            counted += 1
            heard = tester.take() | tracer.take()
            if heard or counted % 10 == 0:
                showing[0].redraw()

    app.run(tick())


if __name__ == "__main__":
    if flipctl is None:
        raise SystemExit("This is a Flipper OS app. Run it from the Apps list on the device.")
    main()
