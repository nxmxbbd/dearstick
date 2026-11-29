"""Each request this package is able to send. Read side only, and by construction.

The builders below are the sole producers of request payloads, and
`is_allowed` runs again before anything reaches a connection
(session.Connection.request). The set: fc3 register reads, the 0x24
challenge, the 0x25 login, and file open / read / close for the performance
file (docs/03, docs/04, docs/06). No builder exists for any other function
or subfunction, and `is_allowed` refuses every other shape.
"""

from __future__ import annotations

FC_READ_HOLDING = 0x03
FC_MGMT = 0x41

SUB_CHALLENGE = 0x24
SUB_LOGIN = 0x25
SUB_FILE_OPEN = 0x05
SUB_FILE_READ = 0x06
SUB_FILE_CLOSE = 0x0C

FILE_PERFORMANCE = 0x0F  # the performance file's type (docs/06 6.2, docs/07)

MAX_REGISTERS = 125
LOGIN_UNIT = 0  # logging in on unit 0 makes the file commands on unit 2 available (docs/04 4.1)
LOGIN_NONCE_LEN = 16
LOGIN_MAC_LEN = 32


def read_registers(unit: int, address: int, count: int) -> bytes:
    """fc3, [unit][03][address:2][count:2] (docs/02 2.3, docs/03)."""
    _check_unit(unit)
    if not 0 <= address <= 0xFFFF:
        raise ValueError("address is out of range")
    if not 1 <= count <= MAX_REGISTERS:
        raise ValueError("count is out of range")
    return bytes([unit, FC_READ_HOLDING]) + address.to_bytes(2, "big") + count.to_bytes(2, "big")


def challenge(unit: int) -> bytes:
    """0x24, [unit][41][24][01][00] (docs/04 4.2)."""
    _check_unit(unit)
    return bytes([unit, FC_MGMT, SUB_CHALLENGE, 0x01, 0x00])


def login(unit: int, nonce: bytes, user: bytes, mac: bytes) -> bytes:
    """0x25, [unit][41][25][totlen][nonce:16][ulen][user][maclen][mac:32] (docs/04 4.3)."""
    _check_unit(unit)
    if len(nonce) != LOGIN_NONCE_LEN:
        raise ValueError("the nonce must be 16 bytes")
    if len(mac) != LOGIN_MAC_LEN:
        raise ValueError("the mac must be 32 bytes")
    if not 1 <= len(user) <= 255 - LOGIN_NONCE_LEN - 2 - LOGIN_MAC_LEN:
        raise ValueError("the user name length is out of range")
    body = nonce + bytes([len(user)]) + user + bytes([len(mac)]) + mac
    return bytes([unit, FC_MGMT, SUB_LOGIN, len(body)]) + body


def file_open(unit: int, file_type: int = FILE_PERFORMANCE) -> bytes:
    """0x05, [unit][41][05][02][type][tag] with tag 00 (docs/06 6.1)."""
    _check_unit(unit)
    _check_file_type(file_type)
    return bytes([unit, FC_MGMT, SUB_FILE_OPEN, 0x02, file_type, 0x00])


def file_read(unit: int, file_type: int, page: int, check: bytes) -> bytes:
    """0x06, [unit][41][06][06][type][page:2][check:3] (docs/06 6.2)."""
    return _paged(unit, SUB_FILE_READ, file_type, page, check)


def file_close(unit: int, file_type: int, check: bytes) -> bytes:
    """0x0C, [unit][41][0C][06][type][page:2][check:3] with page 0 (docs/06 6.3)."""
    return _paged(unit, SUB_FILE_CLOSE, file_type, 0, check)


def _paged(unit: int, sub: int, file_type: int, page: int, check: bytes) -> bytes:
    _check_unit(unit)
    _check_file_type(file_type)
    if not 0 <= page <= 0xFFFF:
        raise ValueError("page is out of range")
    if len(check) != 3:
        raise ValueError("check must hold 3 bytes")
    return bytes([unit, FC_MGMT, sub, 0x06, file_type]) + page.to_bytes(2, "big") + check


def is_allowed(pdu: bytes) -> bool:
    """True for payloads of the shapes built above, and nothing else."""
    if len(pdu) < 2:
        return False
    func = pdu[1]
    if func == FC_READ_HOLDING:
        return len(pdu) == 6 and 1 <= int.from_bytes(pdu[4:6], "big") <= MAX_REGISTERS
    if func != FC_MGMT or len(pdu) < 4 or pdu[3] != len(pdu) - 4:
        return False
    sub = pdu[2]
    if sub == SUB_CHALLENGE:
        return pdu[2:] == bytes([SUB_CHALLENGE, 0x01, 0x00])
    if sub == SUB_LOGIN:
        if len(pdu) < 4 + LOGIN_NONCE_LEN + 1:
            return False
        ulen = pdu[4 + LOGIN_NONCE_LEN]
        mac_at = 4 + LOGIN_NONCE_LEN + 1 + ulen
        return (
            ulen >= 1
            and len(pdu) == mac_at + 1 + LOGIN_MAC_LEN
            and pdu[mac_at] == LOGIN_MAC_LEN
        )
    if sub == SUB_FILE_OPEN:
        return len(pdu) == 6 and pdu[4] == FILE_PERFORMANCE
    if sub in (SUB_FILE_READ, SUB_FILE_CLOSE):
        return len(pdu) == 10 and pdu[4] == FILE_PERFORMANCE
    return False


def _check_unit(unit: int) -> None:
    if not 0 <= unit <= 0xFF:
        raise ValueError("unit is out of range")


def _check_file_type(file_type: int) -> None:
    if file_type != FILE_PERFORMANCE:
        raise ValueError("this package reads the performance file and no other")
