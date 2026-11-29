# 10 --- References

## Vendor documents

- *SUN2000MB V200R023C10 Modbus Interface Definitions*, Issue 02 --- the source of the register meanings, widths and scale factors used in `03` and `07`; the MBAP header (section 7.2.2.2), the exception code list (7.3.2) and the `0x41` file-upload procedure (7.3.7.1) cited in `02`, `05` and `06`.
- *SDongle V200R022C10SPC118 Release Documents* (EDOC1100387520) --- an earlier software version than the tested one. Inside are the *SDongleA-05 MODBUS TCP Guide* (third-party NMS protocols Modbus-TCP or Trina; "Enabling and Disabling SSL on a Third-Party NMS") and the *SDongle Security Maintenance Guide* (documented accounts; `04-session-auth.md`).

## Community

- wlcrs/huawei_solar, discussion #1231 --- a report of the dongle's LAN Modbus TCP port not forwarding full inverter data: https://github.com/wlcrs/huawei_solar/discussions/1231
- wlcrs/huawei_solar, discussion #1412 --- the same restriction, reported a second time: https://github.com/wlcrs/huawei_solar/discussions/1412
- valexi7/Huawei-Modbus-TLS-Server --- a community receiver built for the EMMA's official dial-out: https://github.com/valexi7/Huawei-Modbus-TLS-Server
