# Example: reading the performance file

The bytes below are synthetic from start to finish. Serials, `file-length`, `check` (`2c 94 f6`), the CRC and the values are invented for this page. Login precedes this exchange and is covered in `docs/04-session-auth.md`; no repetition here. Frame layouts, and the evidence labels beneath them, sit in the sections each step cites.

## 1. A live reading with fc3 (no login needed)

```
request   00 01 00 00 00 06 | 02 03 7d 50 00 02
response  00 01 00 00 00 07 | 02 03 04 00 00 0b ed
```

For the framing see `docs/02-transport.md` 2.3; for the plane, `docs/03-modbus-plane.md`.

## 2. Open the performance file

```
request   00 02 00 00 00 06 | 02 41 05 02 0f 00
response  00 02 00 00 00 0e | 02 41 05 0a 0f 00 00 2c 94 f6 00 00 00 c8
```

`file-length` reads `00 00 2c 94` = 11412 bytes --- a 12-byte header plus whole 200-byte records (`docs/07-data-schemas.md` 7.1) --- `frame-len` reads `f6` = 246, and `record-len`, big-endian, `00 00 00 c8` = 200. That makes 47 pages, numbered 0 to 46. The reads carry `check` = `2c 94 f6` (`docs/06-file-protocol.md` 6.1, 6.2).

## 3. Read page 0, then the rest

```
request   00 03 00 00 00 0a | 02 41 06 06 0f 00 00 2c 94 f6
```

The reply is `02 41 06 f9 0f 00 00` plus 246 data bytes, which puts its header `len` at `00 fd`. Pages 1 to 45 go the same route --- a request each, serials `00 04` through `00 30`.

## 4. The last page, and past it

Last comes page 46 (`00 2e`, serial `00 31`), carrying the remaining 11412 - 46 × 246 = 96 bytes: its reply is `02 41 06 63 0f 00 2e` plus 96 data bytes, header `len` `00 67`. Past it, a read is refused:

```
request   00 32 00 00 00 0a | 02 41 06 06 0f 00 2f 2c 94 f6
response  00 32 00 00 00 03 | 02 c1 03
```

A receiver built from these pages does not need that read: `file-length` has already said where the file ends.

## 5. Close

```
request   00 33 00 00 00 0a | 02 41 0c 06 0f 00 00 2c 94 f6
response  00 33 00 00 00 07 | 02 41 0c 03 0f 5a 3c
```

`5a 3c` is the CRC-16/MODBUS, high byte first, over the data of each page read under this open --- here that is 47 pages and, with them, 11412 bytes (`docs/06-file-protocol.md` 6.3).
