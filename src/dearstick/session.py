"""One TCP connection from a dongle: the request / response pairing (docs/02).

The dongle opens the connection; requests go out from the receiver and the
dongle answers, each reply echoing its request's serial. Unsolicited
announcement frames are skipped, and a reply whose serial matches no waiting
request (a late answer to a request that already timed out, say) is
discarded, so a later request can never be credited with it.
"""

from __future__ import annotations

import asyncio
import logging

from . import frame, requests

log = logging.getLogger("dearstick")


class RequestTimeout(Exception):
    """The deadline passed with no reply."""


class ProtocolError(Exception):
    """A reply that fails to match the request it is answering."""


class DeviceException(Exception):
    """An exception frame came back from the dongle (docs/02 2.3)."""

    def __init__(self, func: int, code: int):
        super().__init__(f"exception {code:02x} answering function {func:#04x}")
        self.func = func
        self.code = code


class Connection:
    def __init__(self, reader, writer, *, timeout: float = 10.0):
        self._reader = reader
        self._writer = writer
        self.timeout = timeout
        self._serial = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self.closed = asyncio.Event()
        self.announcements = 0
        self.discarded = 0

    def start(self) -> None:
        self._task = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        try:
            while True:
                fr = await frame.read_frame(self._reader)
                if frame.is_announcement(fr.payload):
                    self.announcements += 1
                    continue
                fut = self._pending.pop(fr.serial, None)
                if fut is None or fut.done():
                    self.discarded += 1
                    log.debug("discarded a reply with serial %d", fr.serial)
                    continue
                fut.set_result(fr.payload)
        except (asyncio.IncompleteReadError, ConnectionError, frame.FrameError, OSError) as exc:
            log.debug("the connection reader stopped: %s", exc)
        finally:
            self.closed.set()
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("the connection is closed"))
            self._pending.clear()

    def _next_serial(self) -> int:
        self._serial = self._serial % 0xFFFF + 1
        return self._serial

    async def request(self, pdu: bytes) -> bytes:
        """Sends a request and hands back the reply payload.

        Raises DeviceException for an exception reply, RequestTimeout,
        ProtocolError on a mismatched reply, ConnectionError once closed.
        """
        if not requests.is_allowed(pdu):
            raise ValueError("the request falls outside the read-side set this package sends")
        async with self._lock:
            if self.closed.is_set():
                raise ConnectionError("the connection is closed")
            serial = self._next_serial()
            fut = asyncio.get_running_loop().create_future()
            self._pending[serial] = fut
            try:
                self._writer.write(frame.encode(serial, pdu))
                payload = await asyncio.wait_for(self._drain_then(fut), self.timeout)
            except asyncio.TimeoutError as exc:
                if exc.errno is not None:  # a socket ETIMEDOUT rather than this request's own deadline
                    raise ConnectionError(f"connection failed: {exc}") from exc
                raise RequestTimeout(f"no reply for function {pdu[1]:#04x}") from None
            except OSError as exc:
                if isinstance(exc, ConnectionError):
                    raise
                raise ConnectionError(f"connection failed: {exc}") from exc  # callers deal with a single kind of loss
            finally:
                self._pending.pop(serial, None)  # whatever the outcome, so a late reply gets discarded
                if fut.done() and not fut.cancelled():
                    fut.exception()  # retrieved, so an error set while the send failed is not reported as lost
        return _check_reply(pdu, payload)

    async def _drain_then(self, fut: asyncio.Future) -> bytes:
        await self._writer.drain()  # inside the timeout, so a stalled peer cannot hold a request open
        return await fut

    async def wait_closed(self, timeout: float) -> bool:
        """Waits at most `timeout` seconds; True when the connection has closed."""
        try:
            await asyncio.wait_for(self.closed.wait(), timeout)
        except asyncio.TimeoutError:
            return False
        return True

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
        self._writer.close()
        try:
            await asyncio.wait_for(self._writer.wait_closed(), self.timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            transport = getattr(self._writer, "transport", None)
            if transport is not None:
                transport.abort()  # buffered bytes a stalled peer will never read cannot hold the close open
            if isinstance(exc, asyncio.CancelledError):
                raise
        except (ConnectionError, OSError):
            pass
        finally:
            self.closed.set()


def _check_reply(pdu: bytes, payload: bytes) -> bytes:
    if len(payload) < 2 or payload[0] != pdu[0]:
        raise ProtocolError(f"reply {payload[:4].hex(' ')} does not answer unit {pdu[0]}")
    code = frame.exception_code(pdu[1], payload)
    if code is not None:
        raise DeviceException(pdu[1], code)
    if payload[1] != pdu[1]:
        raise ProtocolError(f"the reply function {payload[1]:#04x}, against request {pdu[1]:#04x}")
    if pdu[1] == requests.FC_MGMT and (len(payload) < 3 or payload[2] != pdu[2]):
        raise ProtocolError(f"the reply subfunction differs from {pdu[2]:#04x}")
    return payload
