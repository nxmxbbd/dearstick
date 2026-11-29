# 03 --- The Modbus read plane

> Labels as in `02-transport.md`; definitions in `01-provenance.md`.

The vendor's public Modbus interface definitions for the inverter own the register meanings, widths and scale factors (see `10-references.md`); that table is not re-typed here. What this document records is what the plane can reach, how that differs from public descriptions of other access paths, and the exception behavior observed on it.

## 3.1 What is reachable

Function 3 (read holding registers) on unit 2 works **without login**: `[observed]`

- the inverter information and telemetry block (30000-32114), plus
- the inverter settings block (42000 and up).

What fc3 can read is unchanged by logging in (`04-session-auth.md`). `[observed]`

## 3.2 What is not reachable, and how refusals look

- Unit 0 drops fc3 without a sound; unit 1 refuses it with exception `04` (`02-transport.md`). `[observed]`
- An unmapped address on unit 2 returns exception `02` for a read. `[observed]`
- On unit 2 the dongle-side registers 43134 and 43135 cannot be read. Unit 100 answers fc3 for a dongle-side block from 43060 (`02-transport.md` 2.5); its contents, like other dongle-side ranges, are not covered here. `[observed]`

Example (synthetic): an unmapped address, unit 2.

```
request   00 03 00 00 00 06 | 02 03 00 00 00 01
response  00 03 00 00 00 03 | 02 83 02
```

## 3.3 Compared with the LAN Modbus port

The dongle's LAN Modbus TCP port is described by community reports (`10-references.md`) as exposing a restricted subset of the inverter data, no more. The reports serve as orientation, not evidence, and no claim about that port is made here. On this northbound plane the tested unit answers the inverter blocks of 3.1 directly. `[observed]`

## 3.4 Notes for receivers

- For live telemetry, fc3 on unit 2 is enough: no login, no session state. `[observed]`
- The file protocol requires a login (`06-file-protocol.md`); an anonymous file read is refused. `[observed]`
- Values are decoded with the vendor's interface definitions; widths and scale factors are not restated here.
