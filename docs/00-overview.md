# 00 --- Overview

## What this documents

The northbound protocol an SDongle speaks: the connection it opens to its Network Management System (NMS), by default the vendor's cloud.

A separate third-party management connection, off by default and documented for the Modbus-TCP or Trina protocols, is also on offer in the vendor's app (`10-references.md`). No claim about what it carries is made here. `[official-xref]`

## Tested configuration

- An SDongleA-05 (WLAN variant) on software version `V200R022C10SPC210`, the version string as the dongle itself reports it in its announcement frames (`02-transport.md` 2.4)
- A single SUN2000 residential three-phase inverter
- The northbound SSL setting off (`08-tls-mode.md`)

On other versions or plant sizes, behavior may differ. `09-open-questions.md` carries the list of what is known to be unverified.

## Scope

In scope are the plaintext transport and framing, unit addressing, the Modbus read plane, login, the `0x41` command family, the file read protocol, and the performance-data schema.

Out of scope are the dongle's local access point, the contents of TLS sessions, and every write path.

## Read side only

What a receiver reads is what this documentation covers. Write-side and upgrade-class commands exist on the same plane; here they are named as existing and nothing further (`05-mgmt-commands.md` 5.4). A receiver built from these pages sends no write.

## Sections

| file | content |
|---|---|
| `01-provenance.md` | evidence labels and how to report differences |
| `02-transport.md` | transport, framing, exceptions, unit addressing |
| `03-modbus-plane.md` | what fc3 can read |
| `04-session-auth.md` | challenge, login, lockout |
| `05-mgmt-commands.md` | the `0x41` family |
| `06-file-protocol.md` | open, read, close |
| `07-data-schemas.md` | the `MB02` performance file |
| `08-tls-mode.md` | TLS mode, behavior only |
| `09-open-questions.md` | what is not yet understood |
| `10-references.md` | vendor documents and community projects |

Each example byte in `docs/` and `examples/` is synthetic.
