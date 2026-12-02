# 04 --- Session and authentication

> Labels as in `02-transport.md`; definitions in `01-provenance.md`.

## 4.1 When login matters

Live telemetry works with or without login (`03-modbus-plane.md`); the file protocol insists on it (`06-file-protocol.md`). What fc3 can read is not widened by a successful login. `[observed]`

The account in question is the management-system account the vendor's security maintenance guide documents for the dongle (`10-references.md`); its credentials are not reproduced here. The inverter's installer account is a different one, and it goes unanswered on this plane (4.5). `[manual]` `[observed]` That installer account, and turning the northbound SSL setting off, are the subject of the companion repo `yourssincerely`.

Units 0 and 2 both accepted a login. When the login lands on unit 0, the file commands on unit 2 become available to later requests on that TCP connection. How long the login holds there is not established (`09-open-questions.md`). A *session*, in these documents, is one TCP connection that has completed a successful login. Whether a login outlives a reconnect is not established. `[observed]`

## 4.2 Challenge --- `0x24`

```
request   [unit][41][24][01][00]
response  [unit][41][24][len=11][challenge:16][01]
response  [unit][41][24][len=10][challenge:16]
```

Layout `[observed]`.

- The challenge is 16 random bytes, new on each request. `[observed]`
- `len` reads `11` when the trailing `01` is present (seen on units 0 and 2), `10` without it (seen on units 0 and 1); parsing goes by `len`. What the trailing `01` means is undetermined. `[observed]`
- A login made with the most recent challenge on the same connection succeeds; whether an earlier one remains valid is not established. `[observed]`

## 4.3 Login --- `0x25`

```
request   [unit][41][25][totlen][nonce:16][ulen:1][user][maclen:1][mac:32]
          totlen = 16 + 1 + ulen + 1 + 32
response  [unit][41][25][len][status][...]
```

Layout `[observed]` `[app-derived]`.

- `mac` = HMAC-SHA256, keyed with SHA-256 of the password, computed over the 16-byte challenge from `0x24`. At no point does the password cross the wire. `[observed]` `[app-derived]`
- `nonce` is 16 random bytes of the NMS's choosing. The `mac` leaves it out, and its role is not established. `[observed]`
- `status` `0` signals success; other values are undetermined. `[observed]`
- After `status` come further bytes, counted by `len`; their meaning is not established. Parsing goes by `len`. `[observed]`
- A login built with `ulen` one larger than the user name drew no answer at all, rather than a refusal. The request should be built from the user name's actual length. `[observed]`

## 4.4 Other session subfunctions

- `0x0B` --- the companion app's definitions carry an alternate login form. On the northbound plane the tested unit gives it no answer, and a receiver built from these pages does not need it. `[app-derived]` `[observed]`
- `0x26` --- the password change. This documentation leaves the request format out on purpose: a password change writes to the device, and a receiver built from these pages never sends one. The result codes below are for reading device and app behavior: `[app-derived]`

| code | meaning |
|---|---|
| 0 | success |
| 1 | old password wrong |
| 2 | length rejected |
| 3 | complexity rejected |
| 4 | same as old password |
| 5 | same as user name |
| 6 | character set rejected |
| 7 | generic rejection |
| 8 | weak password |
| 9 | locked (10 minutes) |

## 4.5 Lockout

- Wrong passwords five times in a row lock the account for 10 minutes. `[app-derived]`
- Instead of returning a status, a login with an account other than the one in 4.1 can go unanswered --- and so, at times, can the first login after a reconnect (`09-open-questions.md`). A `ulen` one too large (4.3) produces the same silence, so an unanswered login reveals little about its cause. `[observed]`
- A receiver should stop at a refused login and report it. An unanswered one it retries only after a long, growing delay, and never in a loop.

## 4.6 Account model

Within the companion app, residential inverters expose two roles, installer and user; the commercial product line (SmartLogger class) adds an admin role on top. The inverter's installer account and the account of 4.1 are not the same. `[app-derived]` `[observed]`
