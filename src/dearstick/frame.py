"""The frame layer: a 6-byte header in front of a payload (docs/02 2.2-2.4)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

HEADER = struct.Struct(">HHH")  # serial, proto, len
HEADER_LEN = HEADER.size
ANNOUNCEMENT_FUNC_SUB = bytes([0x41, 0x44])  # after the unit byte; it has been seen as 100 and as 0 (docs/02 2.4)


class FrameError(Exception):
    """What arrived on the connection is not a valid frame."""


@dataclass(frozen=True)
class Frame:
    serial: int
    payload: bytes


def encode(serial: int, payload: bytes) -> bytes:
    if not 0 <= serial <= 0xFFFF:
        raise ValueError("transaction serial out of range")
    if len(payload) > 0xFFFF:
        raise ValueError("payload is too long")
    return HEADER.pack(serial, 0, len(payload)) + payload


def decode_header(head: bytes) -> tuple[int, int]:
    """Returns (serial, payload length); proto has to be 0 (docs/02 2.2)."""
    serial, proto, length = HEADER.unpack(head)
    if proto != 0:
        raise FrameError(f"protocol identifier is {proto:#06x}, expected 0")
    return serial, length


async def read_frame(reader) -> Frame:
    """Reads one frame; `reader` must supply an async readexactly(n)."""
    serial, length = decode_header(await reader.readexactly(HEADER_LEN))
    payload = await reader.readexactly(length) if length else b""
    return Frame(serial, payload)


def is_announcement(payload: bytes) -> bool:
    """Unsolicited frames, [unit][41][44], that answer no request (docs/02 2.4).

    Recognized by function and subfunction, whatever the unit: no request this
    package sends carries subfunction 0x44, so no reply can hold it.
    """
    return payload[1:3] == ANNOUNCEMENT_FUNC_SUB


def exception_code(request_func: int, payload: bytes) -> int | None:
    """Returns the code an exception reply carries, else None (docs/02 2.3).

    An exception is [unit][func + 0x80][code], with the addition wrapping at 8 bits.
    """
    if len(payload) == 3 and payload[1] == (request_func + 0x80) & 0xFF:
        return payload[2]
    return None
