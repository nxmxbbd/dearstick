"""Synthetic test data, typed out from docs/07 independently of dearstick.mb02."""

from __future__ import annotations

import datetime as dt

# docs/07 7.3: offset, size, scale; the values below are made up.
RECORD_LAYOUT = {
    "pv1_voltage_v": (6, 2, 10),
    "pv2_voltage_v": (8, 2, 10),
    "pv3_voltage_v": (10, 2, 10),
    "pv4_voltage_v": (12, 2, 10),
    "mppt1_current_a": (18, 4, 100),
    "mppt2_current_a": (22, 4, 100),
    "phase_a_voltage_v": (32, 2, 10),
    "phase_b_voltage_v": (34, 2, 10),
    "phase_c_voltage_v": (36, 2, 10),
    "phase_a_current_a": (38, 4, 1000),
    "phase_b_current_a": (42, 4, 1000),
    "phase_c_current_a": (46, 4, 1000),
    "device_status": (50, 2, 1),
    "inverter_temperature_c": (52, 2, 10),
    "grid_frequency_hz": (56, 2, 100),
    "ac_power_w": (58, 4, 1),
    "daily_energy_kwh": (66, 4, 100),
    "total_energy_kwh": (70, 4, 100),
    "dc_power_w": (90, 4, 1),
}

# docs/07 7.3: the record time counts seconds since 1970 on the device's wall clock; made-up base, 5 min apart.
EPOCH = dt.datetime(1970, 1, 1)
BASE_TIME = dt.datetime(2025, 3, 1, 6, 0, 0)


def record_time(seq: int) -> dt.datetime:
    return BASE_TIME + dt.timedelta(minutes=5 * seq)


def record_values(seq: int) -> dict:
    """Made-up values, plausible ones, differing from record to record."""
    return {
        "pv1_voltage_v": 400.0 + seq % 50,
        "pv2_voltage_v": 400.0 + seq % 50,
        "pv3_voltage_v": 350.5,
        "pv4_voltage_v": 350.5,
        "mppt1_current_a": 5.25,
        "mppt2_current_a": 4.5,
        "phase_a_voltage_v": 230.1,
        "phase_b_voltage_v": 231.2,
        "phase_c_voltage_v": 229.9,
        "phase_a_current_a": 4.321,
        "phase_b_current_a": 4.322,
        "phase_c_current_a": 4.323,
        "device_status": 0x0200,
        "inverter_temperature_c": 31.5,
        "grid_frequency_hz": 50.01,
        "ac_power_w": 3000 + seq % 100,
        "daily_energy_kwh": 12.34,
        "total_energy_kwh": 5678.9,
        "dc_power_w": 3100 + seq % 100,
    }


def encode_record(values: dict, when: dt.datetime) -> bytes:
    rec = bytearray(200)
    rec[0:4] = int((when - EPOCH).total_seconds()).to_bytes(4, "little")
    rec[4:6] = (4).to_bytes(2, "little")  # docs/07 7.3: 4 in each record seen
    for name, (offset, size, scale) in RECORD_LAYOUT.items():
        raw = round(values[name] * scale)
        rec[offset:offset + size] = raw.to_bytes(size, "little", signed=raw < 0)
    return bytes(rec)


def build_mb02(counter: int, records: int | None = None, tail: int = 0, values_for=record_values) -> bytes:
    """A 12-byte header, then `records` records newest first (docs/07 7.1).

    The file stops at a record boundary; `tail` adds that many bytes of an
    older record --- the shape of a read cut short (a read cap, the first
    pages alone).
    """
    if records is None:
        records = min(counter, 60)
    data = bytearray(12 + 200 * records + tail)
    data[0:4] = b"MB02"
    data[4:8] = counter.to_bytes(4, "little")  # docs/07 7.2: the record counter itself
    data[8:12] = counter.to_bytes(4, "little")  # and its duplicate
    for k in range(records + (1 if tail else 0)):
        seq = max(1, counter - k)
        rec = encode_record(values_for(seq), record_time(seq))
        start = 12 + 200 * k
        data[start:start + 200] = rec[: len(data) - start]
    return bytes(data)


def crc16_modbus(data: bytes) -> int:
    """Deliberately separate from dearstick.crc."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc
