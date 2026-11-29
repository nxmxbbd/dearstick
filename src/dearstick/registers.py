"""Live telemetry, over fc3, on the inverter unit (docs/03).

The vendor's public Modbus interface definitions for the inverter decide the
addresses, register types and gains (docs/10). A small telemetry set is what
gets read; values come back already scaled, the unit living in the field
name.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    name: str
    offset: int  # the register's offset within the block
    kind: str  # one of "u16", "i16", "u32", "i32"
    gain: int | None = None  # divide by the gain; None keeps the raw integer


@dataclass(frozen=True)
class Block:
    name: str
    address: int
    count: int
    fields: tuple[Field, ...]


def _pv_fields() -> tuple[Field, ...]:
    out = []
    for i in range(4):
        out.append(Field(f"pv{i + 1}_voltage_v", 2 * i, "i16", 10))
        out.append(Field(f"pv{i + 1}_current_a", 2 * i + 1, "i16", 100))
    return tuple(out)


BLOCKS: tuple[Block, ...] = (
    Block("running_status", 32000, 1, (Field("running_status", 0, "u16"),)),
    Block("alarm_1", 32008, 1, (Field("alarm_1", 0, "u16"),)),
    Block("alarm_2", 32009, 1, (Field("alarm_2", 0, "u16"),)),
    Block("alarm_3", 32010, 1, (Field("alarm_3", 0, "u16"),)),
    Block("pv", 32016, 8, _pv_fields()),
    Block("dc_power", 32064, 2, (Field("dc_power_w", 0, "i32", 1),)),
    Block("ac_power", 32080, 2, (Field("ac_power_w", 0, "i32", 1),)),
    Block(
        "grid_status",
        32085,
        4,
        (
            Field("grid_frequency_hz", 0, "u16", 100),
            Field("efficiency_pct", 1, "u16", 100),
            Field("inverter_temperature_c", 2, "i16", 10),
            Field("insulation_resistance_mohm", 3, "u16", 1000),
        ),
    ),
    Block("device_status", 32089, 1, (Field("device_status", 0, "u16"),)),
    Block("total_energy", 32106, 2, (Field("total_energy_kwh", 0, "u32", 100),)),
    Block("daily_energy", 32114, 2, (Field("daily_energy_kwh", 0, "u32", 100),)),
    Block(
        "grid_phases",
        32069,
        9,
        (
            Field("phase_a_voltage_v", 0, "u16", 10),
            Field("phase_b_voltage_v", 1, "u16", 10),
            Field("phase_c_voltage_v", 2, "u16", 10),
            Field("phase_a_current_a", 3, "i32", 1000),
            Field("phase_b_current_a", 5, "i32", 1000),
            Field("phase_c_current_a", 7, "i32", 1000),
        ),
    ),
)
# The power registers are kW at gain 1000, which leaves the raw value in watts.

_WIDTH = {"u16": 1, "i16": 1, "u32": 2, "i32": 2}


def reply_data(payload: bytes) -> bytes:
    """The register bytes of an fc3 reply [unit][03][count][data], `count` of them."""
    return payload[3:3 + payload[2]] if len(payload) > 2 else b""


def decode_block(block: Block, data: bytes) -> dict[str, float | int]:
    """Decodes the register bytes of one fc3 reply (big-endian registers)."""
    if len(data) != 2 * block.count:
        raise ValueError(f"{block.name}: {len(data)} bytes, expected {2 * block.count}")
    out: dict[str, float | int] = {}
    for f in block.fields:
        start = 2 * f.offset
        raw = data[start:start + 2 * _WIDTH[f.kind]]
        value = int.from_bytes(raw, "big", signed=f.kind.startswith("i"))
        out[f.name] = scale(value, f.gain)
    return out


def scale(value: int, gain: int | None) -> float | int:
    if gain is None or gain == 1:
        return value
    digits = len(str(gain)) - 1
    return round(value / gain, digits)
