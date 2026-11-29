"""The receiver: takes the dongle's connection, polls, and writes JSONL.

One JSON line per live reading and per history record; logs belong to the
`dearstick` logger. A connection from an address outside `allow_from` is
closed before any request, so a host that is not the dongle is never handed
a login (whose MAC it could reuse) and never feeds data into the output.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import ipaddress
import json
import logging
import secrets
import time
from typing import Callable

from . import auth, files, mb02, registers, requests
from .config import Settings
from .session import Connection, DeviceException, ProtocolError, RequestTimeout

log = logging.getLogger("dearstick")

EMPTY_ALLOW_FROM = "allow_from is empty: `dearstick doctor` shows the dongle's address"

READ_OK, READ_OPEN_FAILED, READ_FAILED = "ok", "open failed", "failed"


class OutputError(Exception):
    """A JSON line would not go out (disk full, closed pipe): serving stops."""


class LoginState:
    """Shared between connections: after a refused login, no further login goes out."""

    def __init__(self, retry: float, retry_max: float):
        self.refused_status: int | None = None
        self.next_attempt = 0.0
        self._retry = retry
        self._delay = retry
        self._retry_max = retry_max

    def due(self) -> bool:
        return self.refused_status is None and time.monotonic() >= self.next_attempt

    def unanswered(self) -> float:
        delay = self._delay
        self.next_attempt = time.monotonic() + delay
        self._delay = min(self._delay * 2, self._retry_max)
        return delay

    def succeeded(self) -> None:
        self._delay = self._retry
        self.next_attempt = 0.0


class Receiver:
    """Run it through serve_forever(): that is what ends serving when the output fails."""

    def __init__(self, settings: Settings, emit: Callable[[dict], None]):
        self.settings = settings
        self.emit = emit
        self.login_state = LoginState(settings.login_retry_seconds, settings.login_retry_max_seconds)
        self.last_seq: int | None = None
        self._active: asyncio.Task | None = None
        self._failed: asyncio.Future | None = None
        self._stopping = False
        self._server: asyncio.base_events.Server | None = None

    async def start(self) -> int:
        """Starts listening; returns the bound port."""
        s = self.settings
        if not s.allow_from:
            raise ValueError(EMPTY_ALLOW_FROM)
        self._failed = asyncio.get_running_loop().create_future()  # an OutputError lands in it
        self._server = await asyncio.start_server(self._on_connect, s.listen, s.port)
        port = self._server.sockets[0].getsockname()[1]
        log.info("listening at %s:%d, accepting %s", s.listen, port, ", ".join(sorted(s.allow_from)))
        if not s.can_log_in:
            log.info("no login configured: live readings alone (history needs a login, docs/04 4.1)")
        return port

    async def serve_forever(self) -> None:
        await self.start()  # from here on, the server accepts
        try:
            # Not Server.serve_forever(): cancelled, it waits out the active connection before stop() can end it.
            await self._failed  # it raises OutputError when the output fails; until that or a cancel, it waits
        finally:
            await self.stop()

    async def stop(self) -> None:
        self._stopping = True  # a connection whose callback has yet to run is closed on arrival
        if self._active is not None:
            self._active.cancel()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _on_connect(self, reader, writer) -> None:
        if self._stopping:
            writer.close()
            return
        peer = peer_address(writer)
        if peer not in self.settings.allow_from:
            log.warning("closed a connection from %s: the address is not in allow_from", peer)
            writer.close()
            return
        if self._active is not None and not self._active.done():
            log.info("a new connection from %s takes over from the previous one", peer)
            self._active.cancel()
        self._active = asyncio.current_task()
        log.info("Dear stick: hello again (%s).", peer)
        conn = Connection(reader, writer, timeout=self.settings.request_timeout)
        conn.start()
        try:
            await self._session(conn)
        except (asyncio.CancelledError, OutputError):
            pass  # an output failure is serve_forever's to report
        finally:
            await conn.close()
            log.info("the connection from %s has ended", peer)

    async def _session(self, conn: Connection) -> None:
        s = self.settings
        if await conn.wait_closed(s.settle_seconds):
            return
        if self.login_state.refused_status is None and not self.login_state.due():
            # Otherwise a login cut off by a replacement would hold history back without a word.
            log.info("login waits out an earlier attempt's backoff; next attempt in %d s",
                     self.login_state.next_attempt - time.monotonic())
        logged_in = await self._login(conn)
        next_history = 0.0
        relogged = False
        while not conn.closed.is_set():
            await self._poll_live(conn)
            if conn.closed.is_set() or not self._is_active():
                return  # replaced: the newer connection carries the work from here
            if not logged_in and self.login_state.due():
                logged_in = await self._login(conn)
            if logged_in and s.history and time.monotonic() >= next_history:
                result = await self._read_history(conn)
                if result == READ_OPEN_FAILED and not relogged:
                    logged_in, relogged = False, True  # the login may have lapsed (docs/04 4.1): a single renewal, on the login backoff, until a read works
                elif result == READ_OK:
                    relogged = False
                next_history = time.monotonic() + s.history_minutes * 60
            if await conn.wait_closed(s.poll_seconds):
                return

    async def _login(self, conn: Connection) -> bool:
        s = self.settings
        if not (s.can_log_in and s.history) or not self.login_state.due() or not self._is_active():
            return False
        error: Exception | None = None
        delay: float | None = None
        try:
            challenge = auth.parse_challenge(await conn.request(requests.challenge(requests.LOGIN_UNIT)))
            if not self._is_active():
                return False  # replaced while the challenge was in flight: no login MAC for that connection
            mac = auth.login_mac(s.password, challenge)
            pdu = requests.login(requests.LOGIN_UNIT, secrets.token_bytes(16), s.user, mac)
            # Counted as unanswered before it goes out: a newer connection cutting it off cannot log in at once.
            delay = self.login_state.unanswered()
            status = auth.parse_login_status(await conn.request(pdu))
        except (RequestTimeout, DeviceException, auth.AuthError, ProtocolError, ConnectionError) as exc:
            error = exc
        if not self._is_active():
            return False  # replaced in the meantime: the newer connection logs in when the backoff allows
        if error is not None:
            if delay is None:  # the challenge failed, a lost connection among the causes: unanswered all the same
                delay = self.login_state.unanswered()
            log.warning(
                "login did not complete (%s); next attempt in %d s. The first login after a reconnect "
                "at times goes unanswered, and so can a login with another account (docs/04 4.5).",
                error, delay,
            )
            return False
        if status != 0:
            self.login_state.refused_status = status
            log.error(
                "login refused with status %d; no retry before a restart. Check the account and "
                "password (docs/04 4.1, 4.5).", status,
            )
            return False
        self.login_state.succeeded()
        log.info("the login succeeded")
        return True

    async def _poll_live(self, conn: Connection) -> None:
        values: dict = {}
        missing = []
        for block in registers.BLOCKS:
            if not self._is_active():
                return
            try:
                payload = await conn.request(requests.read_registers(self.settings.unit, block.address, block.count))
                values.update(registers.decode_block(block, registers.reply_data(payload)))
            except (RequestTimeout, DeviceException, ProtocolError, ValueError) as exc:
                missing.append(block.name)
                log.debug("%s: %s", block.name, exc)
            except ConnectionError:
                return
        if values and self._is_active():
            line = {"type": "live", "t": _now_iso(), **values}
            if missing:
                line["missing"] = missing
            self._write(line)

    def _write(self, line: dict) -> None:
        try:
            self.emit(line)
        except (OSError, ValueError) as exc:  # ValueError: writing to a closed stream
            error = OutputError(f"cannot write output: the stream failed: {exc}")
            if self._failed is not None and not self._failed.done():
                self._failed.set_exception(error)
            raise error from exc

    def _is_active(self) -> bool:
        """False once a newer connection has replaced this one or stop() has run, even with the cancel lost."""
        return not self._stopping and self._active is asyncio.current_task()

    def _records_needed(self, counter: int) -> int | None:
        """How many of the newest records to read; None means the whole file.

        No side effects: it runs before the transfer has cleared its CRC check.
        """
        if self.last_seq is None or counter < self.last_seq:
            return None
        return counter - self.last_seq

    async def _read_history(self, conn: Connection) -> str:
        """Reads new records and emits them; READ_OPEN_FAILED tells the caller the login may have lapsed."""
        try:
            data = await files.read_performance_file(conn, self.settings.unit, self._records_needed, self._is_active)
            perf = mb02.decode(data)
        except files.OpenFailed as exc:
            log.warning("the history read failed: %s", exc)
            return READ_OPEN_FAILED
        except (files.HistoryReadError, mb02.DecodeError, ProtocolError, RequestTimeout) as exc:
            log.warning("the history read failed: %s", exc)
            return READ_FAILED
        except ConnectionError:
            return READ_FAILED
        if not self._is_active():
            return READ_FAILED  # replaced mid-read: the new connection reads for itself
        last = self.last_seq
        if last is not None and perf.counter < last:
            log.warning("record counter moved back (%d < %d); starting over", perf.counter, last)
            last = None
        fresh = [r for r in perf.records if last is None or r.seq > last]
        if last is not None and perf.counter - last > len(fresh):
            log.warning("%d record(s) went unread: no longer in the file, or past the read cap", perf.counter - last - len(fresh))
        for rec in sorted(fresh, key=lambda r: r.seq):
            # `time` is the device's wall clock without a zone (docs/07 7.3); `seq` remains the key.
            self._write({"type": "history", "seq": rec.seq, "time": rec.time, **rec.values})
        self.last_seq = perf.counter
        log.info("history: %d new record(s) from %d bytes read", len(fresh), len(data))
        return READ_OK


def peer_address(writer) -> str:
    """The peer's IP address as a string; an IPv4-mapped IPv6 shrinks to IPv4."""
    peer = writer.get_extra_info("peername")
    if not peer:
        return "?"
    try:
        addr = ipaddress.ip_address(peer[0])
    except ValueError:
        return str(peer[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return str(addr)


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def jsonl_writer(stream) -> Callable[[dict], None]:
    def emit(line: dict) -> None:
        stream.write(json.dumps(line, separators=(",", ":")) + "\n")
        stream.flush()

    return emit
