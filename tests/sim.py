"""A synthetic dongle for the tests, built from docs/02-07.

It connects to the receiver (the dongle opens the connection, docs/02 2.1),
answers requests, records each request payload, and flags any request that
fails to be one of the read-side shapes listed in `permitted` (written here
independently of dearstick.requests).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import socket
import struct

from .synthetic import build_mb02, crc16_modbus

def announcement(unit: int) -> bytes:
    """91 synthetic bytes: [unit][41][44] then zeros (docs/02 2.4: unit 100 or 0)."""
    return bytes([unit, 0x41, 0x44]) + bytes(88)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def permitted(p: bytes) -> bool:
    if len(p) >= 6 and p[1] == 0x03:
        return len(p) == 6
    if len(p) >= 4 and p[1] == 0x41:
        if p[2] == 0x24:
            return p[3:] == b"\x01\x00"
        if p[2] == 0x25:
            return p[3] == len(p) - 4
        if p[2] == 0x05:
            return len(p) == 6 and p[3] == 0x02 and p[4] == 0x0F
        if p[2] in (0x06, 0x0C):
            return len(p) == 10 and p[3] == 0x06 and p[4] == 0x0F
    return False


def default_registers() -> dict[int, int]:
    regs: dict[int, int] = {}

    def u16(a, v):
        regs[a] = v & 0xFFFF

    def u32(a, v):
        v &= 0xFFFFFFFF
        regs[a], regs[a + 1] = v >> 16, v & 0xFFFF

    u16(32000, 0x0006)
    u16(32008, 0x0001)
    u16(32009, 0x0002)
    u16(32010, 0x0003)
    for i, (v, c) in enumerate([(4123, 512), (4123, 0), (3555, 498), (3555, 0)]):
        u16(32016 + 2 * i, v)
        u16(32017 + 2 * i, c)
    u32(32064, 4200)
    u32(32080, 4012)
    u16(32085, 5001)
    u16(32086, 9812)
    u16(32087, -45)  # -4.5 degrees: a signed register
    u16(32088, 3000)
    u16(32089, 0x0200)
    u32(32106, 123456)
    u32(32114, 2345)
    for i, v in enumerate([2301, 2312, 2299]):
        u16(32069 + i, v)
    for i, v in enumerate([4321, 4322, -4323]):
        u32(32072 + 2 * i, v)
    return regs


class SimDongle:
    def __init__(
        self,
        *,
        user: bytes = b"tester1",
        password: bytes = b"synthetic-password",
        registers: dict[int, int] | None = None,
        counter: int = 0x1234,
        records: int = 60,
        frame_len: int = 246,
        grow_at_page: int | None = None,  # add one new record at the front (newest first) after serving this page
        login: object = "verify",  # "verify", "silent", "drop" (the connection closes), or a fixed status int
        tls: bool = False,
        announce_every: int = 4,
        early_03: dict[int, int] | None = None,  # page -> the number of refusals
        corrupt_crc: int = 0,  # how many closes hand back a wrong CRC
        silent_page: int | None = None,
        open_refuse: int | None = None,
        late_reply: dict[int, float] | None = None,  # fc3 address -> the delay, in seconds
        announce_same_serial: bool = False,  # announcements borrow the pending request serial
        announce_unit: int = 0x64,  # the announcement's first byte (docs/02 2.4)
        local_addr: tuple[str, int] | None = None,
        record_len: int = 200,  # what the open reply reports
        garble_page0: int = 0,  # how many page-0 replies arrive damaged (the counter bytes), the CRC unaware
        on_page: dict | None = None,  # page -> a callable run after that page is served
        on_fc3: dict | None = None,  # register address -> a callable run before that reply is sent
        on_login=None,  # a callable run before the login reply is sent
        on_challenge=None,  # a callable run before the challenge reply is sent
        fc3_empty: bool = False,  # fc3 replies carry neither byte count nor data
        forget_login_after_closes: set | None = None,  # the login lapses after each of these closes (1 = the first)
    ):
        self.user = user
        self.password = password
        self.registers = default_registers() if registers is None else registers
        self.counter = counter
        self.records = records
        self.frame_len = frame_len
        self.grow_at_page = grow_at_page
        self._perf = build_mb02(counter, records)
        self.login_mode = login
        self.tls = tls
        self.announce_every = announce_every
        self.early_03 = dict(early_03 or {})
        self.corrupt_crc = corrupt_crc
        self.silent_page = silent_page
        self.open_refuse = open_refuse
        self.late_reply = dict(late_reply or {})
        self.announce_same_serial = announce_same_serial
        self.announce_unit = announce_unit
        self.local_addr = local_addr
        self.record_len = record_len
        self.garble_page0 = garble_page0
        self.on_page = dict(on_page or {})
        self.on_fc3 = dict(on_fc3 or {})
        self.on_login = on_login
        self.on_challenge = on_challenge
        self.fc3_empty = fc3_empty
        self.forget_login_after_closes = set(forget_login_after_closes or ())

        self.received: list[bytes] = []
        self.violations: list[bytes] = []
        self.logged_in = False
        self.login_attempts = 0
        self.opens = 0
        self.closes = 0
        self.pages_requested: list[int] = []
        self._challenge = b""
        self._open = False
        self._opened = b""  # the file as it stood at the last open; pages and the page bound come from it (docs/06 6.5)
        self._opened_check = b""
        self._served: list[bytes] = []
        self._writer = None
        self.connected = asyncio.Event()

    @property
    def perf(self) -> bytes:
        return self._perf

    @property
    def file_length(self) -> int:
        return len(self._perf)

    @property
    def pages(self) -> int:
        return -(-self.file_length // self.frame_len)

    @property
    def check(self) -> bytes:
        return self.file_length.to_bytes(4, "big")[2:4] + bytes([self.frame_len])

    def grow(self) -> None:
        """A new record arrives: newest first, everything shifting by one record.

        A transfer already open keeps to the file as it stood at its open,
        and its `check` stays accepted; the grown file is what the next
        open serves (docs/06 6.5).
        """
        self.counter += 1
        self.records += 1
        self._perf = build_mb02(self.counter, self.records)

    async def run(self, host: str, port: int) -> None:
        try:
            reader, writer = await asyncio.open_connection(host, port, local_addr=self.local_addr)
        except OSError:
            return
        self._writer = writer
        self.connected.set()
        try:
            if self.tls:
                writer.write(b"\x16\x03\x01\x00\x05" + bytes(5))
                await writer.drain()
                await reader.read()
                return
            n = 0
            while True:
                head = await reader.readexactly(6)
                serial, proto, length = struct.unpack(">HHH", head)
                payload = await reader.readexactly(length)
                self.received.append(payload)
                if not permitted(payload):
                    self.violations.append(payload)
                n += 1
                if self.announce_every and n % self.announce_every == 0:
                    self._send(serial if self.announce_same_serial else 0x7777, announcement(self.announce_unit))
                await self._handle(serial, payload)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    def _send(self, serial: int, payload: bytes) -> None:
        self._writer.write(struct.pack(">HHH", serial, 0, len(payload)) + payload)

    async def _handle(self, serial: int, p: bytes) -> None:
        unit = p[0]
        if p[1] == 0x03:
            return self._fc3(serial, p)
        if p[1] != 0x41:
            return self._send(serial, bytes([unit, (p[1] + 0x80) & 0xFF, 0x01]))
        sub = p[2]
        if sub == 0x24:
            self._challenge = secrets.token_bytes(16)
            if self.on_challenge is not None:
                self.on_challenge()
            return self._send(serial, bytes([unit, 0x41, 0x24, 0x11]) + self._challenge + b"\x01")
        if sub == 0x25:
            return self._login(serial, p)
        if sub in (0x05, 0x06, 0x0C):
            if not self.logged_in:
                return self._send(serial, bytes([unit, 0xC1, 0x03]))
            return self._file(serial, p)
        return self._send(serial, bytes([unit, 0xC1, 0x04]))

    def _fc3(self, serial: int, p: bytes) -> None:
        unit = p[0]
        addr, count = struct.unpack(">HH", p[2:6])
        if unit == 0:
            return  # broadcast: dropped without a reply (docs/02 2.5)
        if unit == 1:
            return self._send(serial, bytes([unit, 0x83, 0x04]))
        if any(a not in self.registers for a in range(addr, addr + count)):
            return self._send(serial, bytes([unit, 0x83, 0x02]))
        data = b"".join(self.registers[a].to_bytes(2, "big") for a in range(addr, addr + count))
        reply = bytes([unit, 0x03]) if self.fc3_empty else bytes([unit, 0x03, len(data)]) + data
        hook = self.on_fc3.pop(addr, None)
        if hook is not None:
            hook()
        delay = self.late_reply.pop(addr, None)
        if delay:
            asyncio.get_running_loop().call_later(delay, self._send, serial, reply)
        else:
            self._send(serial, reply)

    def _login(self, serial: int, p: bytes) -> None:
        self.login_attempts += 1
        unit = p[0]
        if self.login_mode == "silent":
            return
        if self.login_mode == "drop":
            self._writer.close()
            return
        ok_shape = len(p) >= 21 and p[3] == len(p) - 4
        if ok_shape:
            ulen = p[20]
            user = p[21:21 + ulen]
            mac_at = 21 + ulen
            ok_shape = mac_at < len(p) and p[mac_at] == 32 and len(p) == mac_at + 33
        if not ok_shape:
            return  # a malformed login is dropped without a reply
        mac = p[mac_at + 1:]
        want = hmac.new(hashlib.sha256(self.password).digest(), self._challenge, hashlib.sha256).digest()
        if isinstance(self.login_mode, int):
            status = self.login_mode
        else:
            status = 0 if (user == self.user and hmac.compare_digest(mac, want)) else 1
        self.logged_in = status == 0
        if self.on_login is not None:
            self.on_login()
        self._send(serial, bytes([unit, 0x41, 0x25, 0x22, status]) + bytes(33))

    def _file(self, serial: int, p: bytes) -> None:
        unit, sub = p[0], p[2]
        if sub == 0x05:
            self.opens += 1
            if self.open_refuse is not None:
                return self._send(serial, bytes([unit, 0xC1, self.open_refuse]))
            self._open = True
            self._opened, self._opened_check = self._perf, self.check
            self._served = []
            body = self.file_length.to_bytes(4, "big") + bytes([self.frame_len]) + self.record_len.to_bytes(4, "big")
            return self._send(serial, bytes([unit, 0x41, 0x05, 0x0A, 0x0F]) + body)
        page = int.from_bytes(p[5:7], "big")
        check = p[7:10]
        if sub == 0x06:
            self.pages_requested.append(page)
            if not self._open or (page > 0 and check != self._opened_check) or page * self.frame_len >= len(self._opened):
                return self._send(serial, bytes([unit, 0xC1, 0x03]))
            if self.early_03.get(page, 0) > 0:
                self.early_03[page] -= 1
                return self._send(serial, bytes([unit, 0xC1, 0x03]))
            if page == self.silent_page:
                return
            data = self._opened[page * self.frame_len:(page + 1) * self.frame_len]
            self._served.append(data)  # the close CRC covers what the dongle sent, never what arrived
            sent = data
            if page == 0 and self.garble_page0 > 0:
                self.garble_page0 -= 1
                sent = data[:4] + bytes([data[4] ^ 0xFF]) + data[5:]
            self._send(serial, bytes([unit, 0x41, 0x06, 3 + len(sent), 0x0F]) + page.to_bytes(2, "big") + sent)
            hook = self.on_page.pop(page, None)
            if hook is not None:
                hook()
            if page == self.grow_at_page:
                self.grow_at_page = None
                self.grow()
            return
        # close the file
        self.closes += 1
        if not self._open:
            return self._send(serial, bytes([unit, 0xC1, 0x03]))
        self._open = False
        # The CRC covers the data of each page read under this open (docs/06 6.3).
        crc = crc16_modbus(b"".join(self._served))
        if self.corrupt_crc > 0:
            self.corrupt_crc -= 1
            crc ^= 0x0101
        self._send(serial, bytes([unit, 0x41, 0x0C, 0x03, 0x0F]) + crc.to_bytes(2, "big"))
        if self.closes in self.forget_login_after_closes:
            self.logged_in = False

    def disconnect(self) -> None:
        if self._writer is not None:
            self._writer.close()
