# 09 --- Open questions

Questions the tested unit left open, then two scope limits. Items here either carry `[observed]` behavior behind them or name what has not been seen. Reports and corrections from other units are welcome (see `CONTRIBUTING.md`).

- **Announcement frames.** Unsolicited, about 91 bytes (`02-transport.md` 2.4). What prompts the dongle to send one is not established --- they have followed a successful login and arrived at other times. What chooses between unit 100 and unit 0 is likewise not established. Undecoded, still: the bytes between the subfunction and the ASCII list.
- **`0x33`.** A short reply, an echo of the request length. What it means is undetermined.
- **`0x35`.** Holds state. Understood so far: just the idle answer.
- **Persistent `06`.** On the tested unit, a direct read of a read-refusing file type answers `06` persistently rather than as a passing busy state (`05-mgmt-commands.md` 5.2, `06-file-protocol.md` 6.4). The cause remains unestablished.
- **Login lifetime.** How long a login holds on one connection is not established (`04-session-auth.md` 4.1).
- **Login after a reconnect.** After the dongle reconnects, the first login can go unanswered while a later attempt answers normally (`04-session-auth.md` 4.5). What triggers it is not established.
- **Record time.** Each record opens with the device's local wall-clock time (`07-data-schemas.md` 7.3). How the device goes about setting its clock, and why a newer record can carry an earlier time than an older one (7.1), is not established.
- **File length.** How big the performance file can get, and what it drops when it gets there, is not established (`06-file-protocol.md` 6.5).
- **Reads across a new record.** A transfer during which a new record falls due returns the records the file held at the open; the record comes with the next read (`06-file-protocol.md` 6.5). How the device goes about it is not established --- it might, for example, hold the new record back until the transfer is over, or serve the transfer from a copy taken at the open. Whether the same holds after the file has reached its size limit is likewise not established (the **File length** bullet above).
- **Interrupted transfers.** Whether a later open is affected by an unclosed file, a timeout or a dropped connection is not established.
- **`MB02` header.** Whether the record counter ever resets remains an open question (`07-data-schemas.md` 7.2).
- **`MB02` record.** The tentative fields of 7.4; offset 4; the offsets that vary, 138-141 and 148-151; the daily counters' midnight reset.

Scope limits:

- **More than one inverter.** Unit numbering above 2 stays in the expected, not verified, column.
- **Other software versions.** The observations here trace back to a single dongle software version, `V200R022C10SPC210` (`00-overview.md`). On other versions, the subfunction sets may differ.
