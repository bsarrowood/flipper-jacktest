# Changelog

Dates are YYYY.MM.DD. Versions before 1.0 were developed against Flipper OS in an emulator.

## 0.6.1 (2026.12.31)
- A log set aside by a newer build is named `jacktest-old_build_replaced_<date>_<time>.csv`.
- The line number shown after Save is the line in the file, where the heading is line 1.
- The Test column was removed from the log, since the line number does that job.

## 0.6.0 (2026.12.31)
- Each port keeps its own result and its own path until the app closes.
- Pressing Saved saves the result again, at most once a second, as a marker.
- Date and Time are the first columns of the log.
- IPv6 sits directly under Switch, with no divider.

## 0.5.2 (2026.12.31)
- Each DNS server has its own pair of columns in the log.
- Hops in the log carry their reply times.
- Times are written without a space: `32ms`.

## 0.5.1 (2026.12.31)
- Save adds one line to a single `jacktest.csv` instead of writing a text file per result.
- Text that a spreadsheet could read as a formula is marked as plain text.

## 0.5.0 (2026.12.31)
- Save key.
- Internet row shows the public address, and says `sign-in page` when one is in the way.
- DHCP row says `port wants login` when the port asks for an 802.1X login and offers nothing.
- IPv6: offered prefix, router, and whether it reaches the outside.
- Tagged VLANs seen on the port.
- The listen always runs its full time.

## 0.4.2 (2026.12.31)
- The port choice wraps, with arrows on both sides.
- Run and Path are hidden when the selected port has no link.

## 0.4.1 (2026.12.31)
- Both built-in ports are always offered.

## 0.4.0 (2026.12.31)
- DHCP server, Router, DNS and Internet are laid out in three columns.

## 0.3.2 (2026.12.31)
- Every check is tied to the selected port itself, not only to its address.

## 0.3.1 (2026.12.31)
- Path key moved beside Run.

## 0.3.0 (2026.12.31)
- Path screen: the route to the outside, one router per row.
- Link speed written as `1Gbps`, with a warning row for a slow or half-duplex link.
- The ports are shown under the names on the panel, eth0 and eth1.

## 0.2.0 (2026.12.31)
- Status moved into the rows; the Test row was removed.
- Offered is shown only when it differs from the port's address.
- Vendor names, from the table shared with Network Device Scanner.

## 0.1.0 (2026.12.31)
- First version: link, DHCP offers, gateway, DNS, internet, and the switch by LLDP or CDP.
