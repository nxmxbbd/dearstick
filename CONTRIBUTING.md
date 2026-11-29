# Contributing

Corrections are welcome, as are reports from other units, translations, and fixes to the receiver. The hard rules below are what keep this repository legal, safe and useful; a contribution that cannot meet them does not fit here (a fork is fine).

## Hard rules

**R1 --- No vendor material.** Nothing from device software images, no disassembly or decompilation output, and no excerpts of vendor code or documents, in docs, examples, code, tests or issues. Interface facts --- frame layouts, offsets, codes --- are welcome; how the vendor phrased it is not.

**R2 --- No key material.** Certificates, CA material, private keys and captured handshake artifacts stay out, even in examples or test fixtures. The receiver implements no TLS.

**R3 --- Read side only.** Write-side or upgrade-class command formats, password change included, must not be documented here. Such commands can be named as existing; that is as far as it goes. In code: the receiver sends just what `src/dearstick/requests.py` builds --- fc3 reads, the challenge, the login, and open / read / close of the performance file --- and `is_allowed` there is the gate. However good it is, a change that adds any other request will be closed.

**R4 --- No real-world identifiers.** Examples and tests stick to RFC 5737 addresses, placeholder serials and synthetic values (`tests/synthetic.py`, `tests/sim.py`). Captured traffic bytes, real plant data, serials from actual devices, and account names or passwords are each out of bounds.

**R5 --- Wording.** This repository documents an interface and ships a receiver for standalone NMS implementations that interoperate with it; describe it in those terms. Attack-tool vocabulary, and words like "impersonate" or "spoof", have no place here --- the technical content is identical either way.

**R6 --- Evidence labels.** Each protocol fact carries one of the labels defined in `docs/01-provenance.md`. Tentative findings keep their tentative marking. A fact resting on none of those kinds of evidence is left out. The receiver implements what the docs say; any behavior it depends on belongs in the docs first.

**R7 --- Safety framing stays.** The README's "Legal & safety" statements carry weight; keep them present in docs, examples and translations.

## Reporting a difference

See `docs/01-provenance.md`: include your software version, what you sent, and what came back (serials, file lengths, `check` bytes, record times and values replaced), plus the section it contradicts.

## Tests

```
python -m unittest discover -s tests -t .
```

Built from the docs, the simulator in `tests/sim.py` flags any request that falls outside the read-side set.

## Review checklist

- [ ] R1-R7 checked, each in turn
- [ ] No binaries
- [ ] Each new fact carries its label
- [ ] Example frames: `len` matches the byte count
- [ ] No real identifiers (non-RFC 5737 addresses, real serials, account names)
- [ ] Tests pass; `tests/test_protocol.py`'s allowlist tests are unchanged, or the change gets discussed first
- [ ] No runtime dependency added
