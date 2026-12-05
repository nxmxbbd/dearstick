import asyncio
import unittest
from unittest import mock

from dearstick import files, mb02
from dearstick.session import Connection, RequestTimeout

from .sim import SimDongle

# the two log lines for the close after a failed read, matched by a fragment each
CLOSE_NOT_SENT = "no close was sent"
CLOSE_FAILED = "did not complete"


class ScriptedConnection:
    """Answers an open with the given page size and length, a close with a CRC; records each request."""

    def __init__(self, frame_len: int, file_length: int):
        self.frame_len, self.file_length = frame_len, file_length
        self.sent: list[bytes] = []

    async def request(self, pdu: bytes) -> bytes:
        self.sent.append(pdu)
        if pdu[2] == 0x05:
            return bytes([2, 0x41, 0x05, 0x0A, 0x0F]) + self.file_length.to_bytes(4, "big") + bytes([self.frame_len]) + (200).to_bytes(4, "big")
        if pdu[2] == 0x0C:
            return bytes([2, 0x41, 0x0C, 0x03, 0x0F, 0xFF, 0xFF])
        raise AssertionError(f"unexpected request {pdu.hex()}")


class OpenReplyTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_page_size_of_0_is_refused_and_the_file_closed(self):
        conn = ScriptedConnection(frame_len=0, file_length=1000)
        with self.assertRaises(files.HistoryReadError):
            await files.read_performance_file(conn, 2)
        self.assertEqual([p[2] for p in conn.sent], [0x05, 0x0C])  # open, then close: the open had succeeded

    async def _open_reply_edited(self, edit):
        conn = ScriptedConnection(frame_len=246, file_length=1000)
        answer = conn.request

        async def request(pdu: bytes) -> bytes:
            reply = await answer(pdu)
            return edit(reply) if pdu[2] == 0x05 else reply

        conn.request = request
        with self.assertRaises(files.ProtocolError):
            await files.read_performance_file(conn, 2)
        return conn.sent

    async def test_an_open_reply_failing_validation_is_closed(self):
        sent = await self._open_reply_edited(lambda r: r + b"\x00")
        self.assertEqual([p[2] for p in sent], [0x05, 0x0C])
        self.assertTrue(sent[1].endswith((1000).to_bytes(4, "big")[2:] + bytes([246])))

    async def test_an_open_reply_too_short_for_check_sends_no_close(self):
        with self.assertLogs("dearstick", "INFO") as logs:
            sent = await self._open_reply_edited(lambda r: r[:9])
        self.assertEqual([p[2] for p in sent], [0x05])
        self.assertTrue(any(CLOSE_NOT_SENT in line for line in logs.output), logs.output)
        self.assertFalse(any(CLOSE_FAILED in line for line in logs.output), logs.output)

    async def test_an_open_reply_just_long_enough_for_check_is_closed(self):
        sent = await self._open_reply_edited(lambda r: r[:10])
        self.assertEqual([p[2] for p in sent], [0x05, 0x0C])
        self.assertTrue(sent[1].endswith((1000).to_bytes(4, "big")[2:] + bytes([246])))

    async def test_a_cleanup_close_left_unanswered_is_logged_as_not_completed(self):
        conn = ScriptedConnection(frame_len=0, file_length=1000)
        answer = conn.request

        async def request(pdu: bytes) -> bytes:
            if pdu[2] == 0x0C:
                conn.sent.append(pdu)
                raise RequestTimeout()
            return await answer(pdu)

        conn.request = request
        with self.assertLogs("dearstick", "INFO") as logs, self.assertRaises(files.HistoryReadError):
            await files.read_performance_file(conn, 2)
        self.assertEqual([p[2] for p in conn.sent], [0x05, 0x0C])
        self.assertTrue(any(CLOSE_FAILED in line for line in logs.output), logs.output)
        self.assertFalse(any(CLOSE_NOT_SENT in line for line in logs.output), logs.output)


class PageNumberTests(unittest.IsolatedAsyncioTestCase):
    async def test_more_pages_than_a_page_number_reaches_is_refused_before_reading(self):
        conn = ScriptedConnection(frame_len=1, file_length=0x20000)
        with self.assertRaises(files.HistoryReadError):
            await files.read_performance_file(conn, 2)
        self.assertEqual([p[2] for p in conn.sent], [0x05, 0x0C])  # open, then close: not one page request


class FileReadTests(unittest.IsolatedAsyncioTestCase):
    """files.read_performance_file, against the simulator, over loopback TCP."""

    async def _run(self, sim: SimDongle, timeout: float = 0.5, records_needed=None, reads=None):
        accepted: asyncio.Queue = asyncio.Queue()
        server = await asyncio.start_server(lambda r, w: accepted.put_nowait((r, w)), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        sim.logged_in = True  # login is another test's business
        task = asyncio.create_task(sim.run("127.0.0.1", port))
        reader, writer = await asyncio.wait_for(accepted.get(), 2)
        conn = Connection(reader, writer, timeout=timeout)
        conn.start()
        try:
            try:
                if reads is None:
                    result = await files.read_performance_file(conn, 2, records_needed)
                else:
                    result = [await files.read_performance_file(conn, 2, r) for r in reads]
            except files.HistoryReadError as exc:
                result = exc
        finally:
            await conn.close()
            server.close()
            await asyncio.wait_for(task, 2)
        self.assertEqual(sim.violations, [])
        return result

    async def test_happy_path(self):
        sim = SimDongle()
        data = await self._run(sim)
        self.assertEqual(data, sim.perf)
        self.assertEqual(len(data), sim.file_length)
        self.assertNotEqual(len(data) % 246, 0)  # the last page comes up short
        self.assertEqual((sim.opens, sim.closes), (1, 1))
        self.assertEqual(sim.pages_requested, list(range(sim.pages)))  # nothing beyond the last page

    async def test_head_only(self):
        sim = SimDongle()
        data = await self._run(sim, records_needed=lambda counter: 3)
        self.assertEqual(sim.pages_requested, [0, 1, 2])  # 12 + 3 x 200 bytes fit within three pages
        self.assertEqual(data, sim.perf[:738])
        self.assertEqual(sim.closes, 1)

    async def test_head_only_counts_the_12_byte_header(self):
        sim = SimDongle(frame_len=106)
        data = await self._run(sim, records_needed=lambda counter: 1)
        self.assertEqual(sim.pages_requested, [0, 1])  # 12 + 200 bytes make exactly two pages of 106
        self.assertEqual(mb02.decode(data).records[0].seq, sim.counter)

    async def test_header_only(self):
        sim = SimDongle()
        data = await self._run(sim, records_needed=lambda counter: 0)
        self.assertEqual(sim.pages_requested, [0])
        self.assertEqual(len(data), 246)

    async def test_a_record_added_mid_transfer_comes_with_the_next_read(self):
        sim = SimDongle(grow_at_page=5)  # a record is added right after page 5 is served
        opened = sim.perf
        result = await self._run(sim, reads=[None, None])
        self.assertIsInstance(result, list, result)
        data, grown = result
        self.assertNotEqual(sim.perf, opened)  # the file did grow during the transfer
        self.assertEqual(data, opened)  # the file as it stood at the open, with no reread
        self.assertEqual(grown, sim.perf)
        pages, pages_after = -(-len(opened) // 246), -(-len(sim.perf) // 246)
        self.assertEqual(sim.pages_requested, list(range(pages)) + list(range(pages_after)))
        self.assertNotEqual(pages, pages_after)
        newest = mb02.decode(data).records[0].seq
        seqs = [r.seq for r in mb02.decode(grown).records]
        self.assertEqual(seqs[:2], [newest + 1, newest])  # the added record, on the next read
        self.assertEqual((sim.opens, sim.closes), (2, 2))

    async def test_long_file_is_read_up_to_the_cap(self):
        sim = SimDongle(records=60)
        with mock.patch.object(files, "MAX_READ_BYTES", 2000):
            data = await self._run(sim)
        self.assertEqual(sim.pages_requested, list(range(9)))  # ceil(2000 / 246) pages, newest first
        self.assertEqual(data, sim.perf[:9 * 246])  # CRC-checked against the pages actually read
        self.assertEqual(mb02.decode(data).records[0].seq, sim.counter)
        self.assertEqual((sim.opens, sim.closes), (1, 1))

    async def test_unknown_record_length_is_refused_and_closed(self):
        sim = SimDongle(record_len=256)
        result = await self._run(sim)
        self.assertIsInstance(result, files.HistoryReadError)
        self.assertEqual(sim.pages_requested, [])
        self.assertEqual((sim.opens, sim.closes), (1, 1))

    async def test_early_03_rereads_once(self):
        sim = SimDongle(early_03={7: 1})
        data = await self._run(sim)
        self.assertEqual(data, sim.perf)
        self.assertEqual((sim.opens, sim.closes), (2, 2))

    async def test_early_03_twice_is_reported(self):
        sim = SimDongle(early_03={7: 2})
        result = await self._run(sim)
        self.assertIsInstance(result, files.HistoryReadError)
        self.assertEqual((sim.opens, sim.closes), (2, 2))  # a close after each failed read

    async def test_crc_mismatch_rereads_once(self):
        sim = SimDongle(corrupt_crc=1)
        data = await self._run(sim)
        self.assertEqual(data, sim.perf)
        self.assertEqual(sim.opens, 2)

    async def test_crc_mismatch_twice_is_reported(self):
        sim = SimDongle(corrupt_crc=2)
        result = await self._run(sim)
        self.assertIsInstance(result, files.HistoryReadError)
        self.assertIn("CRC", str(result))
        self.assertEqual(sim.opens, 2)

    async def test_refused_open_sends_no_close(self):
        sim = SimDongle(open_refuse=0x06)
        result = await self._run(sim)
        self.assertIsInstance(result, files.HistoryReadError)
        self.assertEqual((sim.opens, sim.closes), (1, 0))

    async def test_unanswered_page_still_closes(self):
        sim = SimDongle(silent_page=5)
        result = await self._run(sim)
        self.assertIsInstance(result, files.HistoryReadError)
        self.assertEqual((sim.opens, sim.closes), (1, 1))


if __name__ == "__main__":
    unittest.main()
