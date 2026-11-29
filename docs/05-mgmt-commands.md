# 05 --- The `0x41` management command family

> Labels as in `02-transport.md`; definitions in `01-provenance.md`.

## 5.1 Frame

Function `0x41` is the envelope for a family of subfunctions: `[observed]` `[manual]`

```
[unit][41][subfunc][totlen][payload: totlen bytes]
```

After login, the subfunctions in 5.3 answer on unit 2. File open, read and close (`05`, `06`, `0C`) depend on that login (`06-file-protocol.md`); challenge and login answer on unit 0 as well (`04-session-auth.md`). Whether `01`, `04`, `08`, `33` and `35` answer without one is not established. `[observed]`

## 5.2 Exceptions

Refusals arrive in the wrapper from `02-transport.md`: `[unit][C1][code]`. `[observed]` `[manual]` Meanings come from the vendor's exception code list (section 7.3.2, `10-references.md`); the last column records what drew each code on the tested unit.

| code | vendor meaning `[manual]` | seen on the tested unit `[observed]` |
|---|---|---|
| `01` | illegal function | an unavailable subfunction (at least one number) |
| `03` | illegal data value | an illegal value, an unknown file name, or a payload of the wrong shape, for an available subfunction |
| `04` | slave node failure | an unavailable subfunction |
| `06` | slave device busy | a command that exists but is locked in its current state |
| `80` | no permission | not characterized here |

An unavailable subfunction, then, answers `04` (`01` for at least one number), while a malformed request to an available one answers `03` --- except the login whose `ulen` runs one too large, which draws no answer at all (`04-session-auth.md` 4.3). `[observed]`

`06` on the tested unit persists instead of passing, so the vendor's resend rule for a busy start of a file upload (after 10 seconds, at most six times; section 7.3.7.1.1) should not be expected to clear it. `[observed]` `[manual]`

## 5.3 Read-side subfunctions

| sub | behavior | see |
|---|---|---|
| `01` | session status | |
| `04` | file existence check, by name | `06-file-protocol.md` |
| `05` / `06` / `0C` | file open / read / close | `06-file-protocol.md` |
| `08` | a software version string; on unit 2 the same string as one of the inverter's own version registers, not the dongle's version | `02-transport.md` 2.4 |
| `24` / `25` | challenge / login | `04-session-auth.md` |
| `33` | short reply echoing the request length; meaning undetermined | `09-open-questions.md` |
| `35` | stateful query; when idle it answers `[unit][41][35][02][00][00]` | `09-open-questions.md` |

All `[observed]`.

## 5.4 Write-side and upgrade-class subfunctions

This family also holds subfunctions for parameter setting, time sync, software upgrade and account management. Their formats are intentionally absent from these pages, and no receiver built from them ever needs one. `[app-derived]`
