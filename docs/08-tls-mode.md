# 08 --- TLS mode (behavior only)

> Labels as in `02-transport.md`; definitions in `01-provenance.md`.

An officially documented configuration item, the northbound SSL setting is described by the vendor's Modbus guide for a third-party NMS ("Enabling and Disabling SSL on a Third-Party NMS"). On the tested unit the setting also governs the default-NMS connection that these documents describe. `[official-xref]` `[observed]`

With SSL on, the tested unit behaves like this: `[observed]`

- The session runs mutual TLS under an ECDHE-class cipher suite.
- The server's certificate is verified by the dongle.
- A client certificate comes from the dongle; its subject CN is that dongle's serial number.

Inside the TLS session is outside this documentation. A receiver built from these pages runs with the SSL setting off.

This repository holds no certificate, key or CA material, and nothing derived from it should either.
