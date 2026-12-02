# dearstick

> Documentation of the Huawei SDongle's northbound protocol, plus a read-only reference receiver that speaks it.

> No affiliation with Huawei; no endorsement and no support from them. "Huawei", "FusionSolar", "SDongle" and related marks are their owner's property, used here descriptively.

A love story, with receipts.

A SUN2000 inverter keeps busy with measurements --- three-phase voltages and currents, both MPPT strings, a five-minute performance history --- and reports them to a stick. Her home is my own network, a few metres from me. On paper, she is my nearest relation in the cast. Her attention is aimed elsewhere. What matters to her --- the full account, nothing abridged --- travels north over a private protocol to the vendor's cloud: someone far away, in a datacentre she has never seen.

An EMMA was never on my shopping list. (The official dial-out is a job for separate hardware --- an EMMA, which has an active community receiver, or a SmartLogger --- sold separately.) The stick's LAN Modbus port did not tempt me either: by published reports it carries a restricted subset of the data --- enough for several commercial integrations, and without the letters. The app's third-party management setting was out too; its documented protocols are Modbus-TCP and Trina. So I learned the language of the one conversation that counted, and took notes --- frame formats, handshake, command families, file protocol, data schema --- with each fact pinned to the evidence behind it: observation on the wire, the public manuals, the official Modbus guide, or the companion app's protocol definitions. Fact by fact, labeled.

Then came the part with no dignity in it. I wrote back.

A standalone NMS implementation, somewhere on my own network, answers her messages --- on schedule, in her own language. The arrangement has never drawn a remark from her; I have stopped auditioning ways to mention it. Her letters go to a datacentre she has never laid eyes on. The replies arrive from a few metres away.

I went in with my eyes open.

## Why the name

Nothing in the protocol calls for a salutation, but my replies open with one anyway. That salutation gave the repository its name.

## What this is

The stick, formally, is an SDongle: a small plug-in module made for Huawei SUN2000 residential systems, whose job is reporting the plant to the vendor's cloud. The reporting conversation --- the private northbound protocol the stick runs with its Network Management System, which by default is that cloud --- had, as far as anything published shows, never been written up in one piece. The vendor's publications cover the Modbus framing underneath it and a file-upload procedure for the inverter; the conversation itself is not among them. Some documentation exists now, and this repository is it: transport and framing, unit addressing, the Modbus read plane, session and authentication, the management command family, the file read protocol, the performance-data schema, and the TLS mode as far as observed behavior goes. The sections sit in `docs/`; the annotated example frames --- synthetic from the first byte to the last --- sit in `examples/`.

Beside the documentation stands a read-only reference receiver, in `src/`, so that "documented" here can mean "it runs", not merely "it was written down". The receiver reads. It does not write --- it is built so that it cannot (see "Running the receiver").

The documentation stops at the read side. The interface has write-shaped corners --- parameter setting, time sync, firmware upgrade, account management --- and they sit on the same plane; their formats are left out on purpose. A receiver built from these pages has no use for them. If you arrived hoping for a document that helps you write to the device, this is not that document, and it has no plans to become one.

## Why it exists

My plant reports to a cloud; my home network was not on the delivery list. That is the incident report.

Stated neutrally, the official menu offered: the stick's LAN Modbus port, carrying by published reports a restricted subset of the plant data --- a subset that several commercial integrations are built on, and usefully so; the app's third-party management setting, whose documented protocols are Modbus-TCP and Trina; and the official dial-out, on separate hardware sold separately --- an EMMA, which has an active community receiver, or a SmartLogger. The stick's full telemetry --- the three-phase figures, both MPPT strings, the five-minute performance history --- rides, as far as anything published shows, none of the stick's documented options. The private northbound protocol is what it rides. The subject of this repository is that protocol.

I wanted the full conversation --- and, if I am honest, I wanted a place in it. The wanting produced this repository: the private northbound interface, written down instead of left mysterious.

As for the correspondence, it continues, answered from inside my own network. Of my part in it, the documentation says exactly what you see here and not a word more.

## What's inside

- **Overview & provenance** --- the scope, the tested configuration, and what each fact rests on: four kinds of evidence, a provenance label on every fact. A fact that stands on observation alone says so; one cross-checked against the official Modbus guide says that as well.
- **Transport & framing** --- the envelope: TCP, the frame header, exception frames, and the peace I eventually made with there being no CRC at this layer.
- **Unit addressing** --- broadcast, the inverter sitting behind the stick, the unit bytes carried by the announcement frames, and who answers at which address.
- **The Modbus read plane** --- which register blocks the northbound side can reach, and how the exception codes act on this plane. Register semantics point at the vendor's public Modbus documentation rather than re-typing it.
- **Session & authentication** --- the challenge, the login, the result codes a password change can return, and what lockout does.
- **The 0x41 management command family** --- the command map, the family's exception semantics, and how an unknown subfunction tells itself apart from a malformed request.
- **The file read protocol** --- open, read, close; page addressing; where the file ends and the checksum that closes it; the one file class documented here, and the shape of a refusal.
- **The performance-data schema** --- the five-minute history records taken field by field, with their scale factors, each record stamped with its own time. Tentative fields keep their tentative marking: a confident guess costs more than a confession.
- **TLS mode** --- behavior as observed, with the internals left out. The document contains no certificate material, and none belongs in a derivative of it.
- **Open questions** --- the observations that lack an explanation so far. The section carries weight; it is not an appendix.
- **Example frames** --- an annotated walkthrough whose bytes are synthetic, from the first to the last. Captured traffic is reproduced nowhere in this repository.
- **The reference receiver** --- `src/dearstick`: live telemetry, the five-minute history, a setup check that walks the steps one at a time, and tests run against a simulator built from these pages.

## Running the receiver

Python 3.11 or newer, and nothing else.

```
pip install .
cp examples/dearstick.toml dearstick.toml    # then edit it
dearstick doctor -c dearstick.toml           # waits for the connection, checks each step
dearstick serve -c dearstick.toml > readings.jsonl
```

`doctor` takes the setup one step at a time --- a connection arrives, it is plaintext rather than TLS, live telemetry answers, the login lands, the first page of the history file comes back --- and a step that fails names the documentation section that accounts for it. First run it with `allow_from` empty: it prints where the connection came from and stops after the TLS check, before a single request goes out. Put that address in, then run it again. It exits 0 if each step passed, 1 if a step failed or its output or port could not be used, 3 if a step was skipped, 2 on a usage or configuration error, and 130 on interruption with Ctrl-C.

`serve` writes a JSON line for each live reading (roughly every 30 seconds by default) and one for each five-minute history record; the logs go to standard error. When a line cannot be written --- a full disk, a closed pipe --- `serve` stops. It exits 0 when a Ctrl-C or SIGTERM stops it, 1 when the output cannot be opened or written or the port cannot be bound, 2 on a usage or configuration error. Live telemetry needs no login; history does. A history record carries `seq`, its number from the record counter, and `time`, the record's time as the device's clock reports it: local wall-clock time with no time zone, not UTC (`docs/07-data-schemas.md` 7.3). While the inverter is off nothing is written, so the newest record can be hours old, and record times are not always in order: identify records by `seq`, not by `time` (7.1). The first read after start covers the file up to its newest 1 MiB (rounded up to a full page); later reads take just the pages that hold new records. Nothing is kept across restarts, so a restart writes the records still in the file a second time: deduplicate by `seq`, which can repeat should the record counter reset (`docs/09-open-questions.md`).

Its full sending vocabulary: fc3 register reads, the challenge, the login, and open / read / close of the performance file. Nothing else. Each request is built inside `src/dearstick/requests.py` and, before anything goes onto the connection, checked against that set again. A connection from an address outside `allow_from` is closed before a single request goes out. The password is taken from `password_file` or from the `DEARSTICK_PASSWORD` environment variable when it is set (the variable wins) --- never from the configuration file, and never from the command line; the user name yields to `DEARSTICK_USER`. A refused login is not retried before a restart; an unanswered one is retried after 15 minutes and then increasingly rarely --- and so is one cut off by a new connection from the dongle. After a reconnect, the first login at times goes unanswered (`docs/09-open-questions.md`). A performance file that stops opening makes `serve` log in again before the next read: no established figure exists for how long a login holds on one connection.

Getting the dongle to connect to the receiver, and turning off the northbound SSL setting the receiver needs off, sit outside this repository; they are the subject of the companion repository `yourssincerely` (https://github.com/nxmxbbd/yourssincerely), which holds the tool for turning that setting off and the runbook for bringing the dongle's connection to a receiver.

## Honesty notes

Observed behavior rests on one firmware line --- an SDongleA-05 on firmware V200R022C10SPC210, with a SUN2000 residential inverter --- and may differ across firmware generations. Where the understanding is partial, the open-questions section holds it, and the tentative fields in the schema keep their markers out in the open. Credibility is ranked over completeness here; when the two quarrel, completeness loses.

The receiver's tests run against a simulator built from these pages, failure paths included: refused logins, unanswered logins, early end-of-file, checksum mismatches, late replies, dropped and replaced connections, connections from unexpected addresses. A simulator agrees with the documentation by the way it was built; it tests the documentation, not the device.

## Who this is for

Builders of standalone NMS receivers, people writing data-portability tooling, and anyone who has caught themselves wondering what their roof has been telling a datacentre. The documentation stays on the read side: no write command is documented in it, and no receiver built from it ever needs one.

## Legal & safety

This project has no affiliation with Huawei and is neither endorsed nor supported by them.

Its use belongs on equipment you own or are authorized to administer, and nowhere else.

Vendor support relationships may be affected by third-party tooling; check your warranty terms and local law.

Provided as-is, without warranty. This is not legal advice.

## License

The code and configuration examples (`src/`, `tests/`, `examples/*.toml`) are MIT --- see `LICENSE`. The documentation (`docs/`, the other files in `examples/`, and this README) is CC BY 4.0 --- see `docs/LICENSE`.
