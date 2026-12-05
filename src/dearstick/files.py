"""Reading the performance file --- open, pages, close (docs/06 6.5).

1. Open type 0F. The reply carries the file length, the page size and
   `check`. Pages number ceil(file-length / page size); the last is short.
2. Page 0 comes first (the MB02 header). A caller that wants just the newest
   records can stop after the pages holding them; otherwise read to the
   last page, or to MAX_READ_BYTES. No page past the last one is ever asked for.
3. Close whenever an open succeeded, failed reads included, and set the
   close's CRC-16/MODBUS against the bytes read.
4. After an exception 03 during the reads or a CRC mismatch, open and read
   a second time; if that fails too, report it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from . import requests
from .crc import crc16_modbus
from .mb02 import HEADER_SIZE, RECORD_SIZE
from .session import DeviceException, ProtocolError, RequestTimeout

log = logging.getLogger("dearstick")

MAX_READ_BYTES = 1 << 20  # at most the newest 1 MiB: records sit newest first
_CHECK = slice(7, 10)  # an open reply's `check` bytes; the parser and the cleanup close share them (docs/06 6.1, 6.2)


class HistoryReadError(Exception):
    """The performance file did not come back complete and consistent."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code  # the dongle's exception code, when the cause was a refusal


class OpenFailed(HistoryReadError):
    """The open met a refusal, or no answer."""


class _Retryable(HistoryReadError):
    pass


@dataclass(frozen=True)
class OpenInfo:
    file_length: int
    frame_len: int
    record_len: int
    check: bytes  # the low two bytes of file_length, then frame_len (docs/06 6.2)

    def page_len(self, page: int) -> int:
        return min(self.frame_len, self.file_length - page * self.frame_len)


def parse_open(payload: bytes, file_type: int) -> OpenInfo:
    """[unit][41][05][0A][type][file-length:4][frame-len:1][record-len:4] (docs/06 6.1)."""
    if len(payload) != 14 or payload[3] != 0x0A or payload[4] != file_type:
        raise ProtocolError(f"an unexpected open reply {payload[:5].hex(' ')} ({len(payload)} bytes)")
    file_length = int.from_bytes(payload[5:9], "big")
    frame_len = payload[9]
    record_len = int.from_bytes(payload[10:14], "big")
    return OpenInfo(file_length, frame_len, record_len, payload[_CHECK])


def parse_page(payload: bytes, file_type: int, page: int, length: int) -> bytes:
    """[unit][41][06][len][type][page:2][data]; len = 3 + data length (docs/06 6.2)."""
    if len(payload) < 7 or payload[3] != 3 + length or payload[4] != file_type:
        raise ProtocolError(f"an unexpected page reply {payload[:7].hex(' ')} (expected {length} data bytes)")
    if int.from_bytes(payload[5:7], "big") != page:
        raise ProtocolError(f"the request named page {page}, the reply brought {int.from_bytes(payload[5:7], 'big')}")
    data = payload[7:]
    if len(data) != length:
        raise ProtocolError(f"page {page}: {len(data)} data bytes arrived, expected {length}")
    return data


def parse_close(payload: bytes, file_type: int) -> int:
    """[unit][41][0C][03][type][crc:2], CRC high byte first (docs/06 6.3)."""
    if len(payload) != 7 or payload[3] != 0x03 or payload[4] != file_type:
        raise ProtocolError(f"an unexpected close reply {payload.hex(' ')}")
    return int.from_bytes(payload[5:7], "big")


async def read_performance_file(
    conn,
    unit: int = 2,
    records_needed: Callable[[int], int | None] | None = None,
    keep_going: Callable[[], bool] | None = None,
) -> bytes:
    """Returns the performance file, or its first pages, with the CRC checked.

    `records_needed(counter)` receives the header's record counter once
    page 0 is in, and answers how many of the newest records are wanted, or
    None for the whole file. A file longer than MAX_READ_BYTES is read up
    to that size, rounded up to a whole page.
    `keep_going()` runs before each open and each page; False ends the
    transfer (a file already opened still gets closed).
    """
    failures = []
    for attempt in (1, 2):
        try:
            return await _transfer(conn, unit, records_needed, keep_going)
        except _Retryable as exc:
            failures.append(exc)
            log.info("performance file read, attempt %d, failed: %s", attempt, exc)
    raise HistoryReadError("; ".join(map(str, failures)), failures[-1].code)


async def _transfer(conn, unit: int, records_needed, keep_going) -> bytes:
    file_type = requests.FILE_PERFORMANCE
    if keep_going is not None and not keep_going():
        raise HistoryReadError("stopped ahead of the open")  # a reread counts too
    try:
        opened = await conn.request(requests.file_open(unit, file_type))
    except DeviceException as exc:
        raise OpenFailed(f"the open was refused with exception {exc.code:02x}", exc.code) from None
    except RequestTimeout:
        raise OpenFailed("the open was not answered") from None

    data = bytearray()
    check = opened[_CHECK]
    try:
        info = parse_open(opened, file_type)
        if info.frame_len == 0:  # the open has succeeded by this point: the failure path must still close the file
            raise HistoryReadError("the open reply gives a page size of 0")
        if info.file_length < HEADER_SIZE:
            raise HistoryReadError(f"a file length {info.file_length} is less than the header")
        if info.record_len != RECORD_SIZE:
            raise HistoryReadError(f"a record length {info.record_len}; the receiver here reads {RECORD_SIZE}-byte records")
        readable = min(info.file_length, MAX_READ_BYTES)
        last = -(-readable // info.frame_len) - 1
        if last > 0xFFFF:
            raise HistoryReadError(f"a page size of {info.frame_len} needs more pages than a 2-byte page number can reach")
        page = 0
        while page <= last:
            if keep_going is not None and not keep_going():
                raise HistoryReadError(f"stopped ahead of page {page}")
            try:
                payload = await conn.request(requests.file_read(unit, file_type, page, info.check))
            except DeviceException as exc:
                if exc.code == 0x03:
                    raise _Retryable(f"the read was refused at page {page} with exception 03", exc.code) from None
                raise HistoryReadError(f"the read was refused at page {page} with exception {exc.code:02x}", exc.code) from None
            except RequestTimeout:
                raise HistoryReadError(f"page {page} was not answered") from None
            data += parse_page(payload, file_type, page, info.page_len(page))
            if page == 0 and records_needed is not None and len(data) >= HEADER_SIZE:
                wanted = records_needed(int.from_bytes(data[4:8], "little"))
                if wanted is not None:
                    need = min(readable, HEADER_SIZE + max(0, wanted) * RECORD_SIZE)
                    last = min(last, -(-need // info.frame_len) - 1)
            page += 1
        if readable <= len(data) < info.file_length:
            log.info("the file holds %d bytes; the newest %d were read", info.file_length, len(data))
    except BaseException:
        await _close_quietly(conn, unit, check)
        raise

    try:
        crc = parse_close(await conn.request(requests.file_close(unit, file_type, info.check)), file_type)
    except DeviceException as exc:
        raise HistoryReadError(f"the close was refused with exception {exc.code:02x}", exc.code) from None
    except RequestTimeout:
        raise HistoryReadError("the close was not answered") from None
    if crc != crc16_modbus(bytes(data)):
        raise _Retryable(f"the close CRC {crc:04x} does not match the {len(data)} bytes read")
    return bytes(data)


async def _close_quietly(conn, unit: int, check: bytes) -> None:
    try:
        pdu = requests.file_close(unit, requests.FILE_PERFORMANCE, check)
    except ValueError as exc:  # an open reply too short to hold `check`; no close can be built, so nothing goes out
        log.info("no close was sent after a failed read: %s", exc)
        return
    try:
        await conn.request(pdu)
    except Exception as exc:  # the transfer has already failed; report that, not this
        log.info("a close after a failed read did not complete: %s", exc)
