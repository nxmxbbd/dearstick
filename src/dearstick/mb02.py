"""The performance file --- `MB02` (docs/07).

Twelve header bytes, then 200-byte records newest first, up to the file
length. A read that stops early (the first pages, a read cap) can land
inside a record; the incomplete record is ignored. A record opens with its
time and the confirmed fields of docs/07 7.3; the tentative fields of 7.4
stay undecoded. docs/07 does not settle signedness; quantities that can go
negative in the physical world (power, current, temperature) are read as
signed, codes and the remaining quantities as unsigned.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .registers import scale

HEADER_SIZE = 12
RECORD_SIZE = 200
MAGIC = b"MB02"
TIME_OFFSET = 0  # 4 little-endian bytes (docs/07 7.3)
_EPOCH = dt.datetime(1970, 1, 1)

# field name, offset, size, signed, gain
FIELDS: tuple[tuple[str, int, int, bool, int | None], ...] = (
    ("pv1_voltage_v", 6, 2, False, 10),
    ("pv2_voltage_v", 8, 2, False, 10),
    ("pv3_voltage_v", 10, 2, False, 10),
    ("pv4_voltage_v", 12, 2, False, 10),
    ("mppt1_current_a", 18, 4, True, 100),
    ("mppt2_current_a", 22, 4, True, 100),
    ("phase_a_voltage_v", 32, 2, False, 10),
    ("phase_b_voltage_v", 34, 2, False, 10),
    ("phase_c_voltage_v", 36, 2, False, 10),
    ("phase_a_current_a", 38, 4, True, 1000),
    ("phase_b_current_a", 42, 4, True, 1000),
    ("phase_c_current_a", 46, 4, True, 1000),
    ("device_status", 50, 2, False, None),
    ("inverter_temperature_c", 52, 2, True, 10),
    ("grid_frequency_hz", 56, 2, False, 100),
    ("ac_power_w", 58, 4, True, 1),
    ("daily_energy_kwh", 66, 4, False, 100),
    ("total_energy_kwh", 70, 4, False, 100),
    ("dc_power_w", 90, 4, True, 1),
)


class DecodeError(Exception):
    """The data is no `MB02` performance file."""


@dataclass(frozen=True)
class Record:
    seq: int  # the record counter minus the record's position; position 0 is the newest (docs/07 7.2)
    time: str  # the device's local wall-clock time, ISO 8601, no zone (docs/07 7.3)
    values: dict


@dataclass(frozen=True)
class PerformanceFile:
    counter: int  # the total of records written (docs/07 7.2)
    records: tuple[Record, ...]


def decode(data: bytes) -> PerformanceFile:
    """Decodes a whole file, or the first pages of one."""
    if len(data) < HEADER_SIZE:
        raise DecodeError(f"{len(data)} bytes, which is shorter than the header")
    if data[:4] != MAGIC:
        raise DecodeError("the file does not begin with MB02")
    counter = int.from_bytes(data[4:8], "little")  # offset 8 carries a second copy (docs/07 7.2)
    held = (len(data) - HEADER_SIZE) // RECORD_SIZE
    records = []
    for index in range(min(held, counter)):
        start = HEADER_SIZE + index * RECORD_SIZE
        rec = data[start:start + RECORD_SIZE]
        records.append(Record(counter - index, record_time(rec), decode_record(rec)))
    return PerformanceFile(counter, tuple(records))


def record_time(rec: bytes) -> str:
    """Seconds counted from 1970-01-01 00:00 on the device's clock: local time there, not UTC (docs/07 7.3)."""
    seconds = int.from_bytes(rec[TIME_OFFSET:TIME_OFFSET + 4], "little")
    return (_EPOCH + dt.timedelta(seconds=seconds)).isoformat(timespec="seconds")


def decode_record(rec: bytes) -> dict:
    if len(rec) != RECORD_SIZE:
        raise DecodeError(f"a record of {len(rec)} bytes")
    out = {}
    for name, offset, size, signed, gain in FIELDS:
        value = int.from_bytes(rec[offset:offset + size], "little", signed=signed)
        out[name] = scale(value, gain)
    return out
