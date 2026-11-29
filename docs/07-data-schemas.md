# 07 --- The performance file (`MB02`)

> Labels as in `02-transport.md`; definitions in `01-provenance.md`.

Five-minute records, newest first, are what the performance file (type `0F`; `06-file-protocol.md`) holds. Field meanings are grounded in their agreement with live fc3 telemetry from the same moments; the units are the vendor's interface definitions' own. `[observed]` `[manual]`

## 7.1 Layout

```
offset 0     header (12 bytes)
offset 12    record 0  (newest)
offset 212   record 1  (older)
...          200-byte records, newest first
             up to file-length (06-file-protocol.md 6.1)
```

The layout is `[observed]`. A record boundary is where the file ends: `file-length` is 12 plus a multiple of 200. An early-stopping read (6.5) can land partway through a record; the incomplete one is ignored. `[observed]`

A record opens with its time (7.3). While the inverter runs, consecutive records usually sit five minutes apart; around start-up and shut-down the gap can shrink to seconds. With the inverter off (at night, on the tested unit) no record is written, so the newest record can be hours older than the read. Order is not guaranteed among record times: a newer record has carried an earlier time than an older one. Records are identified by their number (7.2) rather than their time. `[observed]`

## 7.2 Header

| offset | size | content |
|---|---|---|
| 0 | 4 | magic `MB02` (ASCII) |
| 4 | 4 | record counter: total records written, little-endian |
| 8 | 4 | a copy of the record counter |

All `[observed]`. Each record grows the counter by one, so --- as long as it does not reset --- the difference between two reads is the count of new records (`09-open-questions.md`). Record number counter - *k* is record *k*.

## 7.3 Record fields

Offsets are counted within the 200-byte record, and the values are little-endian integers throughout. A field in a 4-byte slot whose upper bytes were zero in each record seen cannot have its 16- and 32-bit readings told apart; take 32 bits. Signedness is an open matter: the values seen were non-negative without exception. `[observed]`

The time at offset 0 counts seconds from 1970-01-01 00:00 on the device's clock --- local wall-clock time, not UTC: treated as UTC in conversion, it yields the local date and time. No time zone travels with it. Live fc3 telemetry logged at that local time agrees with it. `[observed]`

| offset | size | field | unit |
|---|---|---|---|
| 0 | 4 | record time (above), read as unsigned | 1 s |
| 4 | 2 | `4` in every record seen; meaning undetermined | --- |
| 6, 8, 10, 12 | 2 each | PV1-PV4 string voltage | 0.1 V |
| 18 | 4 | MPPT1 current | 0.01 A |
| 22 | 4 | MPPT2 current | 0.01 A |
| 32, 34, 36 | 2 each | grid voltage L1 / L2 / L3 | 0.1 V |
| 38, 42, 46 | 4 each | grid current L1 / L2 / L3 | 0.001 A |
| 50 | 2 | device status; same value as the inverter's device-status register at the same moment | --- |
| 52 | 2 | inverter temperature | 0.1 °C |
| 56 | 2 | grid frequency | 0.01 Hz |
| 58 | 4 | AC power | 1 W |
| 66 | 4 | daily energy | 0.01 kWh |
| 70 | 4 | total energy | 0.01 kWh |
| 90 | 4 | DC power | 1 W |

Offsets, widths and byte order `[observed]`; units `[manual]`, and field meanings both --- except the time's unit and meaning, which are `[observed]` alone.

## 7.4 Tentative fields

These fields move in ways that look right but remain unconfirmed. Treat each as unconfirmed until a second source agrees. `[observed]`

| offset | size | candidate meaning | why tentative |
|---|---|---|---|
| 78, 82 | 4 each | a daily-accumulating pair, export / import-like | rises by day, holds at night; not cross-checked against a register |
| 94 | 4 | daily apparent energy (0.01 kVAh?) | slow rise, unit inferred |
| 98, 100, 102, 104 | 2 each | four auxiliary temperatures (0.1 °C) | values fit, sensors not identified |
| 108, 110 | 2 each | a slowly decreasing pair | meaning unknown |

Between offset 112 and the record's end, each byte position held the same value in every record seen --- zero, or `FF` / `7F` sentinel patterns like `FFFFFFFF` and `7FFFFFFF`, consistent with the tested plant having no battery or storage --- offsets 138-141 and 148-151 excepted; those vary, and their meaning is undetermined. `[observed]`

Undetermined, too, are the offsets absent from 7.3 and 7.4, and how the daily counters (66, 78, 82, 94) reset at midnight (`09-open-questions.md`).
