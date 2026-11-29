# 01 --- Provenance

Each protocol fact in these documents carries a label naming the evidence behind it. Facts resting on none of these kinds of evidence are left out.

| label | evidence |
|---|---|
| `[observed]` | seen on the wire, between the tested dongle and an NMS |
| `[manual]` | the vendor's public device manuals and Modbus interface definitions |
| `[official-xref]` | the vendor's official Modbus TCP guide for the dongle |
| `[app-derived]` | the protocol definitions shipped in the vendor's companion app |

A fact carrying two labels rests on both.

Cited for orientation and nothing else, community reports (`10-references.md`) back no protocol fact.

## Tentative and unverified

- **Tentative** flags a field or meaning that fits the evidence without being confirmed (for example `07-data-schemas.md` 7.4). The marking stays until a second source agrees.
- **Expected, not verified** flags behavior inferred from structure rather than seen --- unit numbering on plants with more than one inverter, for instance.
- What remains unexplained sits in `09-open-questions.md`.

## Examples

The example bytes are synthetic throughout: serials, file lengths, `check` bytes, challenges and values are invented for illustration. Captured traffic appears nowhere in this repository.

## Reporting a difference

If your unit behaves differently, open an issue containing your software version, what you sent and what came back (serials, file lengths, `check` bytes, record times and values replaced), plus the section it contradicts.
