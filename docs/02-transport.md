# 02 --- Transport, framing and unit addressing

> Labels: `[observed]` on the wire · `[manual]` public device manuals · `[official-xref]` the vendor's official Modbus guide · `[app-derived]` the companion app's protocol definitions. See `01-provenance.md`.

## 2.1 Transport

- The dongle opens the connection: TCP to its configured NMS address, by default the vendor's cloud, is initiated by it. When it comes to opening the connection, the NMS side only listens. `[observed]` How that address gets configured, and how a connection is brought to a receiver, sit outside this documentation --- the latter is the subject of the companion repo `yourssincerely`.
- The northbound port on the tested unit is **27250**. `[observed]`
- With the northbound SSL setting off, the channel is bare plaintext TCP. That SSL setting is an officially documented configuration item; TLS-mode behavior is covered by `08-tls-mode.md`. `[observed]` `[official-xref]`

## 2.2 Frame format

A frame, either direction, is a 6-byte header plus a payload, with big-endian header fields. The header is the Modbus TCP (MBAP) header of the vendor's interface definitions (section 7.2.2.2), the unit identifier counted as the first payload byte. `[observed]` `[app-derived]` `[manual]`

```
+----------+----------+----------+---------------------+
| serial:2 | proto:2  |  len:2   | payload (len bytes) |
+----------+----------+----------+---------------------+
```

- `serial` --- the transaction number (the MBAP transaction identifier), echoed unchanged by the responder. `[observed]` `[manual]`
- `proto` --- the Modbus protocol identifier, `0x0000` whichever direction it travels. `[observed]` `[app-derived]` `[manual]`
- `len` --- the payload length in bytes; `len` alone delimits the frames. `[observed]`

**No CRC** exists at this layer, and none rides in the payload either; the sole checksum documented here is the file CRC that closes a file read (`06-file-protocol.md` 6.3). `[observed]` `[app-derived]`

## 2.3 Payload and exceptions

The payload is a Modbus RTU-shaped unit with the checksum stripped off: `[unit:1][func:1][data...]`. `[observed]` `[app-derived]`

An exception reply takes the form `[unit][func + 0x80][code]`, the addition wrapping at 8 bits. For standard function codes (below `0x80`) that is the familiar `func | 0x80`; function `0x92` in a request comes back as `0x12`. `[observed]`

Example (synthetic): reading two registers on unit 2.

```
request   00 01 00 00 00 06 | 02 03 7d 50 00 02
response  00 01 00 00 00 07 | 02 03 04 00 00 0b ed
```

Example (synthetic): a read refused on unit 1.

```
request   00 02 00 00 00 06 | 01 03 7d 50 00 02
response  00 02 00 00 00 03 | 01 83 04
```

## 2.4 Unsolicited announcement frames

Frames that answer no request are sent by the dongle. The header is the usual one; the payload runs about 91 bytes and opens with `64 41 44` or `00 41 44` --- unit 100 or unit 0, function `0x41`, subfunction `0x44`. Unit 100 has come with a nonzero header `serial`; unit 0 with `0000`. `[observed]`

On the tested unit they have shown up within seconds after a successful login (`04-session-auth.md`) and at other times as well; a connection that sent nothing got none while it was under watch. `[observed]`

An ASCII list of `key=value` pairs, separated by `;`, ends the payload. On the tested unit the list names the dongle's model and software version, and carries its serial number. Between the subfunction and the list sit bytes that are not decoded (`09-open-questions.md`). `[observed]`

A receiver recognizes these frames by function `0x41` plus subfunction `0x44` --- a combination no request in these pages uses, whatever the unit byte and the `serial` --- and skips them without disturbing the request/response pairing. It depends on neither their timing nor their presence.

## 2.5 Unit addressing

| unit | behavior on the tested unit |
|---|---|
| `0` | Broadcast. fc3 reads are dropped without a reply. The `0x24` challenge and the `0x25` login both get answers (`04-session-auth.md`). `[observed]` |
| `1` | An fc3 read here is refused with exception `04`. The `0x24` challenge draws an answer. What unit 1 addresses remains unestablished. `[observed]` |
| `2` | Serves fc3 with the inverter's telemetry and settings registers, no login needed (`03-modbus-plane.md`). Login (`04-session-auth.md`) and the `0x41` file and management commands (`05`, `06`) are accepted on it. `[observed]` |
| `100` | One of the two unit bytes the announcement frames carry (2.4; the other is 0). It answers the `0x24` challenge, and fc3 for a dongle-side register block from 43060; fc3 at 0, 30000 and 42000 comes back with exception `02`. A receiver built from these pages leaves it alone. `[observed]` |

Testing covered a single-inverter plant only. Upward numbering from 2 for further inverters is expected, not verified.

Register writes (fc6 / fc16) fall outside this documentation. A receiver built from these pages has no reason to send them, and nothing in these pages requires them.
