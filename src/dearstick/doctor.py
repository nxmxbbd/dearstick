"""`dearstick doctor`: the setup, walked one step at a time.

1. a connection arrives          4. login (allowed address + credentials only)
2. it is plaintext, not TLS       5. the first page of the performance file
3. live telemetry answers fc3
Each failure names the documentation section behind it. No failed login gets
a retry here.
"""

from __future__ import annotations

import asyncio
import secrets

from . import auth, files, mb02, registers, requests
from .config import Settings
from .receiver import OutputError, peer_address
from .session import Connection, DeviceException, ProtocolError, RequestTimeout

EXCEPTION_HINTS = {
    0x01: "an illegal function (docs/05 5.2)",
    0x02: "the register address is unmapped (docs/03 3.2)",
    0x03: "illegal data value: a bad value, an unknown file or a malformed request (docs/05 5.2)",
    0x04: "slave node failure; this is how unit 1 refuses fc3 (docs/02 2.5, docs/05 5.2)",
    0x06: "slave device busy; on the tested unit it persists (docs/05 5.2, docs/09)",
    0x80: "no permission was granted (docs/05 5.2)",
}

class ListenError(Exception):
    """The doctor could not listen at the configured address."""


PARTIAL = 3  # a step was skipped; 2 belongs to the command line's usage / configuration errors


def hint_text(code: int) -> str:
    return EXCEPTION_HINTS.get(code, "not listed in docs/05 5.2")


def close_unclaimed(first: asyncio.Future) -> None:
    """Once the wait gave up: a connection that arrived at the deadline is closed; accept() closes later ones."""
    if first.done() and not first.cancelled():
        first.result()[1].close()
    else:
        first.cancel()


class _Prefixed:
    """A reader that hands back, first, the bytes already consumed during sniffing."""

    def __init__(self, prefix: bytes, reader):
        self._prefix = prefix
        self._reader = reader

    async def readexactly(self, n: int) -> bytes:
        if self._prefix:
            take, self._prefix = self._prefix[:n], self._prefix[n:]
            if len(take) == n:
                return take
            return take + await self._reader.readexactly(n - len(take))
        return await self._reader.readexactly(n)


class Doctor:
    def __init__(self, settings: Settings, out=None, wait: float = 600.0, sniff: float = 5.0):
        if out is None:
            def out(line: str) -> None:
                try:
                    print(line, flush=True)  # progress stays visible when redirected into a file
                except (OSError, ValueError) as exc:
                    raise OutputError(f"cannot write output: the stream failed: {exc}") from exc
        self.s = settings
        self.out = out
        self.wait = wait
        self.sniff = sniff

    def _ok(self, msg: str) -> None:
        self.out(f"  ok    {msg}")

    def _fail(self, msg: str) -> int:
        self.out(f"  FAIL  {msg}")
        return 1

    def _skip(self, msg: str) -> int:
        self.out(f"  skip  {msg}")
        return PARTIAL

    async def run(self) -> int:
        s = self.s
        first: asyncio.Future = asyncio.get_running_loop().create_future()

        def accept(reader, writer) -> None:
            if first.done():
                writer.close()  # one connection is diagnosed; the others get nothing
            else:
                first.set_result((reader, writer))

        try:
            server = await asyncio.start_server(accept, s.listen, s.port)
        except OSError as exc:
            raise ListenError(f"cannot listen at {s.listen}:{s.port}: {exc}") from exc
        port = server.sockets[0].getsockname()[1]
        got = None
        try:
            self.out(f"[1/5] waiting (up to {self.wait:.0f} s) for a connection on {s.listen}:{port}")
            got = await asyncio.wait_for(asyncio.shield(first), self.wait)
        except asyncio.TimeoutError:
            return self._fail(
                "no connection arrived. The connection is opened by the dongle, to its configured NMS address "
                "(docs/02 2.1); bringing that connection to this host is outside this repository --- "
                "the companion repo yourssincerely covers bringing it here."
            )
        finally:
            server.close()
            if got is None:  # timed out, or cancelled
                close_unclaimed(first)
        reader, writer = got
        try:
            return await self._diagnose(reader, writer)
        finally:
            writer.close()

    async def _diagnose(self, reader, writer) -> int:
        s = self.s
        peer = peer_address(writer)
        self._ok(f"connection from {peer}")
        if s.allow_from and peer not in s.allow_from:
            return self._fail(f"{peer} is not in allow_from. When it is the dongle, or a router translating its address, add it.")

        self.out("[2/5] plaintext, or TLS")
        try:
            head = await asyncio.wait_for(reader.readexactly(2), self.sniff)
        except asyncio.TimeoutError:
            head = b""
        except (asyncio.IncompleteReadError, ConnectionError):  # a reset before a single byte
            return self._fail("the connection went away before anything arrived")
        if head == b"\x16\x03":
            return self._fail(
                "the connection opened with a TLS handshake: the northbound SSL setting is on. "
                "This receiver needs that setting off (docs/02 2.1, docs/08); the companion repo "
                "yourssincerely has the tool for turning it off."
            )
        self._ok("plaintext" + ("" if head else f" (nothing sent during the first {self.sniff:.0f} s)"))
        if not s.allow_from:
            return self._skip(
                f"if {peer} is the dongle, put it in allow_from and run doctor again: "
                "nothing goes to an address outside allow_from"
            )

        conn = Connection(_Prefixed(head, reader), writer, timeout=s.request_timeout)
        conn.start()
        try:
            return await self._steps(conn)
        finally:
            await conn.close()

    async def _steps(self, conn: Connection) -> int:
        s = self.s
        self.out(f"[3/5] live telemetry, unit {s.unit}")
        block = registers.BLOCKS[0]  # decoded the way serve decodes it, so an empty reply fails here as well
        try:
            payload = await conn.request(requests.read_registers(s.unit, block.address, block.count))
            registers.decode_block(block, registers.reply_data(payload))
        except DeviceException as exc:
            return self._fail(f"fc3 was refused with exception {exc.code:02x}: {hint_text(exc.code)}")
        except RequestTimeout:
            return self._fail(f"fc3 went unanswered on unit {s.unit}; unit 0 drops fc3 silently (docs/02 2.5)")
        except (ProtocolError, ConnectionError) as exc:
            return self._fail(f"fc3: {exc} (docs/02 2.2)")
        except ValueError as exc:
            return self._fail(f"fc3 answered, but without the register data asked for: {exc} (docs/02 2.3)")
        self._ok("fc3 answered" + (f"; {conn.announcements} announcement frame(s) went by" if conn.announcements else ""))

        self.out("[4/5] the login")
        if not s.history:
            return self._skip("history is disabled in the configuration, so serve will not log in")
        if s.user and not s.password:
            return self._skip("a user is set but no password: give password_file or DEARSTICK_PASSWORD (docs/04 4.1)")
        if not s.can_log_in:
            return self._skip("no account configured; live readings run without one, history needs it (docs/04 4.1)")
        try:
            challenge = auth.parse_challenge(await conn.request(requests.challenge(requests.LOGIN_UNIT)))
        except RequestTimeout:
            return self._fail("the challenge was not answered (docs/04 4.2)")
        except (DeviceException, auth.AuthError, ProtocolError, ConnectionError) as exc:
            return self._fail(f"challenge: {exc} (docs/04 4.2)")
        try:
            pdu = requests.login(requests.LOGIN_UNIT, secrets.token_bytes(16), s.user, auth.login_mac(s.password, challenge))
            status = auth.parse_login_status(await conn.request(pdu))
        except RequestTimeout:
            return self._fail(
                "login went unanswered. The first login after a reconnect at times goes unanswered (run doctor "
                "again later), and so can a login with another account (docs/04 4.5). No retry."
            )
        except (DeviceException, auth.AuthError, ProtocolError, ConnectionError) as exc:
            return self._fail(f"login: {exc} (docs/04 4.3)")
        if status != 0:
            return self._fail(
                f"login was refused with status {status}: check the account and password (docs/04 4.1). "
                "Retrying in a loop is out: five wrong passwords lock the account for 10 minutes (docs/04 4.5)."
            )
        self._ok("the login succeeded")

        self.out("[5/5] the performance file's first page")
        try:
            # The transfer serve itself uses, header only: open, page 0, close, CRC compared.
            data = await files.read_performance_file(conn, s.unit, lambda _counter: 0)
        except files.HistoryReadError as exc:
            if exc.code is not None:
                return self._fail(f"{exc}: {hint_text(exc.code)}")
            return self._fail(f"{exc} (docs/06 6.5)")
        except (RequestTimeout, ProtocolError, ConnectionError) as exc:
            return self._fail(f"performance file: {exc} (docs/06 6.5)")
        if data[:4] != mb02.MAGIC:
            return self._fail("page 0 fails to begin with MB02 (docs/07 7.2)")
        self._ok("page 0 begins with MB02; the file is closed, the CRC matches")
        self.out("all steps passed: `dearstick serve` ought to work with this configuration")
        return 0
