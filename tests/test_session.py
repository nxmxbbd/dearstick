import asyncio
import contextlib
import gc
import unittest

from dearstick import frame, requests
from dearstick.session import Connection, RequestTimeout


class StubWriter:
    """A stand-in transport: records frames, can stall in drain()."""

    def __init__(self, reader: asyncio.StreamReader, stall: bool = False, stall_close: bool = False):
        self.reader = reader
        self.drain_error: OSError | None = None
        self.stall = stall
        self.stall_close = stall_close
        self.aborted = False
        self.transport = self  # the abort() a real StreamWriter's transport provides
        self.frames: list[bytes] = []
        self.on_write = None

    def write(self, data: bytes) -> None:
        self.frames.append(data)
        if self.on_write is not None:
            self.on_write(data)

    async def drain(self) -> None:
        if self.drain_error is not None:
            raise self.drain_error
        if self.stall:
            await asyncio.Event().wait()

    def close(self) -> None:
        self.reader.feed_eof()

    async def wait_closed(self) -> None:
        if self.stall_close and not self.aborted:
            await asyncio.Event().wait()

    def abort(self) -> None:
        self.aborted = True


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def connection(self, timeout: float, stall: bool = False, stall_close: bool = False):
        reader = asyncio.StreamReader()
        writer = StubWriter(reader, stall, stall_close)
        conn = Connection(reader, writer, timeout=timeout)
        conn.start()
        self.addAsyncCleanup(conn.close)
        return conn, reader, writer

    async def test_late_reply_is_discarded(self):
        conn, reader, writer = await self.connection(0.05)

        def on_write(data: bytes) -> None:
            serial, _ = frame.decode_header(data[:6])
            if serial == 2:  # request 1's reply turns up late, just before request 2's own
                reader.feed_data(frame.encode(1, b"\x02\x03\x02\x00\x11"))
                reader.feed_data(frame.encode(2, b"\x02\x03\x02\x00\x22"))

        writer.on_write = on_write
        with self.assertRaises(RequestTimeout):
            await conn.request(requests.read_registers(2, 32000, 1))
        reply = await conn.request(requests.read_registers(2, 32008, 1))
        self.assertEqual(reply[-1], 0x22)
        self.assertEqual(conn.discarded, 1)
        self.assertEqual(conn._pending, {})

    async def test_stalled_send_is_bounded_by_the_timeout(self):
        conn, _, _ = await self.connection(0.05, stall=True)
        try:
            await asyncio.wait_for(conn.request(requests.read_registers(2, 32000, 1)), 1)
            outcome = "answered"
        except RequestTimeout:
            outcome = "request timeout"
        except asyncio.TimeoutError:
            outcome = "hung past the request timeout"
        self.assertEqual(outcome, "request timeout")
        self.assertEqual(conn._pending, {})

    async def test_cancelled_request_leaves_nothing_pending(self):
        conn, _, _ = await self.connection(5)
        task = asyncio.create_task(conn.request(requests.read_registers(2, 32000, 1)))
        await asyncio.sleep(0.02)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(conn._pending, {})


    async def test_close_is_bounded_when_the_peer_never_drains(self):
        conn, _, writer = await self.connection(0.05, stall_close=True)
        self.addCleanup(setattr, writer, "stall_close", False)  # runs first: the cleanup close cannot be allowed to hang
        try:
            await asyncio.wait_for(conn.close(), 1)
            outcome = "closed"
        except asyncio.TimeoutError:
            outcome = "hung past the request timeout"
        self.assertEqual(outcome, "closed")
        self.assertTrue(writer.aborted)
        self.assertTrue(conn.closed.is_set())


    async def test_socket_errors_surface_as_connection_errors(self):
        conn, _, writer = await self.connection(0.5)
        writer.drain_error = OSError(113, "No route to host")  # an OSError that is no ConnectionError
        try:
            await conn.request(requests.read_registers(2, 32000, 1))
            outcome = "answered"
        except ConnectionError:
            outcome = "ConnectionError"
        except OSError as exc:
            outcome = f"raw {type(exc).__name__}"
        self.assertEqual(outcome, "ConnectionError")
        self.assertEqual(conn._pending, {})


    async def test_a_socket_timeout_is_a_connection_error_not_a_request_timeout(self):
        conn, _, writer = await self.connection(0.5)
        writer.drain_error = TimeoutError(110, "Connection timed out")  # errno set: the socket's, not the request's
        try:
            await conn.request(requests.read_registers(2, 32000, 1))
            outcome = "answered"
        except RequestTimeout:
            outcome = "RequestTimeout"
        except ConnectionError:
            outcome = "ConnectionError"
        self.assertEqual(outcome, "ConnectionError")


    async def test_a_cancelled_close_still_aborts_and_marks_closed(self):
        conn, _, writer = await self.connection(5, stall_close=True)
        self.addCleanup(setattr, writer, "stall_close", False)  # runs first: the cleanup close cannot be allowed to hang
        closing = asyncio.create_task(conn.close())
        await asyncio.sleep(0.05)
        closing.cancel()  # e.g. stop() cancelling a session still closing
        with contextlib.suppress(asyncio.CancelledError):
            await closing
        self.assertTrue(closing.cancelled())  # the cancel is passed along, not swallowed
        self.assertTrue(writer.aborted)
        self.assertTrue(conn.closed.is_set())


    async def test_a_failed_send_leaves_no_unretrieved_reply_error(self):
        conn, reader, writer = await self.connection(5)
        gate = asyncio.Event()

        async def failing_drain():
            await gate.wait()
            raise ConnectionResetError("reset while sending")

        writer.drain = failing_drain
        reported: list = []
        asyncio.get_running_loop().set_exception_handler(lambda loop, ctx: reported.append(ctx.get("message", "")))
        task = asyncio.create_task(conn.request(requests.read_registers(2, 32000, 1)))
        await asyncio.sleep(0.02)
        reader.feed_eof()  # the reader ends first, failing the pending reply
        await asyncio.sleep(0.02)
        gate.set()  # then the send fails as well
        with contextlib.suppress(ConnectionError):
            await task
        del task
        gc.collect()
        await asyncio.sleep(0)
        self.assertEqual([m for m in reported if "never retrieved" in m], [])


if __name__ == "__main__":
    unittest.main()
