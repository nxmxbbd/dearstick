# 06 --- The file read protocol

> Labels as in `02-transport.md`; definitions in `01-provenance.md`.

Reading a file takes three steps --- open, read the pages, close --- using `0x41` subfunctions on unit 2, after login. The frames below are payloads; the header lives in `02-transport.md`. `[observed]`

Section 7.3.7.1 of the vendor's Modbus interface definitions lays out the same three steps as a file upload for the inverter: start (`0x05`), upload data (`0x06`) and complete (`0x0C`) (`10-references.md`). The dongle's frames keep to that outline; added fields are called out where they appear. `[manual]`

## 6.1 Open --- `0x05`

```
request   [02][41][05][02][type][tag]
response  [02][41][05][0A][type][file-length:4][frame-len:1][record-len:4]
```

- `tag` is ignored by the device. `[observed]`
- `file-length`, big-endian, is the file's length in bytes --- the vendor's definitions' own term. Exactly that many bytes come back from a complete read, and the value grows as records are added. `[observed]` `[manual]`
- `frame-len` counts the data bytes in a page `[manual]`; the tested unit gives `F6` = 246 `[observed]`.
- `record-len`, big-endian, is `00 00 00 C8` = 200 (read little-endian it would be ≈3.4×10⁹): one record's size, in line with the record layout of `07-data-schemas.md`. The vendor's definitions file these bytes as device-specific data. `[observed]` `[manual]`

## 6.2 Read --- `0x06`

```
request   [02][41][06][06][type][page:2][check:3]
response  [02][41][06][F9][type][page:2][data:246]
```

- `page` is a 2-byte big-endian page number starting at 0 `[observed]`; the vendor's definitions name it the frame number `[manual]`.
- Page count is `file-length` / `frame-len`, rounded up. Each page holds `frame-len` data bytes but the last, which holds the remainder; its `len` byte is 3 plus that count. `[observed]`
- `check` copies three bytes out of the open response: the low two of `file-length`, and `frame-len`. Any `check` is accepted at page 0; above page 0 a wrong `check` returns exception `03`. No such field exists in the vendor's definitions. `[observed]`
- A read past the last page returns exception `03`. That code also answers a wrong `check` and any read following a close, so the last page is known from `file-length`, not from the code. `[observed]`
- Many pages make up the performance file (type `0F`, tag `00`); its length shifts with what it holds (6.5). `[observed]`

## 6.3 Close --- `0x0C`

```
request   [02][41][0C][06][type][page:2][check:3]
response  [02][41][0C][03][type][crc:2]
```

- The request's fields match a read's; the vendor's close request carries just the file type, making `page` and `check` the dongle's additions. Closing with `page` 0 is accepted. `[observed]` `[manual]`
- `crc` is a CRC-16/MODBUS, high byte first, taken over the data bytes of the pages read under that open, in order: the full file after a complete read, the leading pages after a partial one, `FF FF` (the CRC of nothing) when no page was read. These bytes are the file CRC in the vendor's definitions' terms. `[observed]` `[manual]`
- Reads return `03` after a close, until the file is opened again. `[observed]`

## 6.4 File classes

On the tested unit, the existence check (`0x04`, by name; `05-mgmt-commands.md`) answers for these data files: `[observed]`

- `perfmg_1_minute`
- `perfmg_backup_b`
- `back_uploadfile`
- `alarmg_critical`

Their contents are not documented here. The performance file (type `0F`, 6.5; `07-data-schemas.md`) opens by type rather than by name, and which of these names, if any, belongs to it is not established. It is also the one file documented here. Under the login of `04-session-auth.md` 4.1, certain other file types refuse reads: at open with `03`, at a direct read with `06`. No other account logged in on the tested unit (4.5 there). `[observed]`

## 6.5 A receiver's read sequence

1. Log in, on unit 0 or unit 2 (`04-session-auth.md`).
2. Open type `0F`, keeping `file-length`, `frame-len` and `check` from the response.
3. Start reading at page 0. The whole file means reading to the last page (6.2); for just the newest records, stop past the pages holding them: a 12-byte header and 200 bytes per record (`07-data-schemas.md` 7.1), with the header's record counter giving the number of new ones (7.2). A `03` at any point up to the last page means the read failed.
4. Close --- after a failure too --- and set `crc` against the CRC-16/MODBUS of the bytes read. On a `03` or a mismatch, open again and reread once; if the second attempt fails too, report it.
5. Confirm the data starts with `MB02` (`07-data-schemas.md`).

A new record can fall due while a transfer is under way, between the open and the close. Such a transfer is not refused: every page, up to the last, answers to the `check` taken from the open, and so does the close. The records the transfer returns are those the file held at the open --- none is shifted, and none is from after the open. The new record comes with the next read. `[observed]` What this leaves open is in `09-open-questions.md`.

A matching `crc` says the bytes read under an open arrived intact (6.3). What follows a timeout or a dropped connection is undetermined.

Records being added changes the file's length; a receiver reads it from `file-length` instead of assuming one. `[observed]`
