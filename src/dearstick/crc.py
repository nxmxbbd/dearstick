"""CRC-16/MODBUS: the checksum a file close hands back (docs/06 6.3)."""


def crc16_modbus(data: bytes) -> int:
    """A reflected polynomial 0xA001, an initial value of 0xFFFF, and no final XOR."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc
