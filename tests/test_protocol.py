import asyncio
import ast
import hashlib
import hmac
import pathlib
import unittest

from dearstick import auth, frame, mb02, registers, requests
from dearstick.crc import crc16_modbus

from .synthetic import build_mb02, record_time, record_values

SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "dearstick"


def h(s: str) -> bytes:
    return bytes.fromhex(s)


class FrameTests(unittest.TestCase):
    def test_encode_matches_docs_example(self):
        # docs/02 2.3: reading two registers on unit 2
        self.assertEqual(frame.encode(1, h("02037d500002")), h("000100000006 02037d500002"))

    def test_nonzero_proto_is_rejected(self):
        with self.assertRaises(frame.FrameError):
            frame.decode_header(h("000100010006"))

    def test_exception_wraps_at_8_bits(self):
        self.assertEqual(frame.exception_code(0x03, h("018304")), 0x04)
        self.assertEqual(frame.exception_code(0x41, h("02c103")), 0x03)
        self.assertEqual(frame.exception_code(0x92, h("021203")), 0x03)
        self.assertIsNone(frame.exception_code(0x03, h("0203020001")))

    def test_announcement_by_function_and_subfunction(self):
        # docs/02 2.4: the first byte has turned up as 100 and as 0; function 41, subfunction 44.
        self.assertTrue(frame.is_announcement(h("644144") + bytes(88)))
        self.assertTrue(frame.is_announcement(h("004144") + bytes(88)))
        self.assertFalse(frame.is_announcement(h("024124")))
        self.assertFalse(frame.is_announcement(h("00c144")))  # an exception reply is not an announcement
        self.assertFalse(frame.is_announcement(h("0041")))

    def test_read_frame_across_split_chunks(self):
        async def go():
            r = asyncio.StreamReader()
            data = frame.encode(7, h("02037d500002")) + frame.encode(8, b"")
            for i in range(len(data)):
                r.feed_data(data[i:i + 1])
            r.feed_eof()
            return await frame.read_frame(r), await frame.read_frame(r)

        a, b = asyncio.run(go())
        self.assertEqual((a.serial, a.payload), (7, h("02037d500002")))
        self.assertEqual((b.serial, b.payload), (8, b""))


class CrcTests(unittest.TestCase):
    def test_check_value(self):
        self.assertEqual(crc16_modbus(b"123456789"), 0x4B37)

    def test_empty_is_ffff(self):
        # docs/06 6.3: closing without a page read returns FF FF
        self.assertEqual(crc16_modbus(b""), 0xFFFF)


class RequestTests(unittest.TestCase):
    def test_builders_match_examples(self):
        # examples/file-read-walkthrough.md
        check = h("2c94f6")
        self.assertEqual(requests.read_registers(2, 0x7D50, 2), h("02037d500002"))
        self.assertEqual(requests.file_open(2), h("024105020f00"))
        self.assertEqual(requests.file_read(2, 0x0F, 0, check), h("024106060f00002c94f6"))  # walkthrough step 3
        self.assertEqual(requests.file_read(2, 0x0F, 47, check), h("024106060f002f2c94f6"))  # step 4, beyond the end
        self.assertEqual(requests.file_close(2, 0x0F, check), h("02410c060f00002c94f6"))  # walkthrough step 5
        self.assertEqual(requests.challenge(0), h("0041240100"))

    def test_login_layout(self):
        nonce, mac = bytes(range(16)), bytes(range(32))
        for user in (b"a", b"tester1", b"x" * 20):
            pdu = requests.login(0, nonce, user, mac)
            self.assertEqual(pdu[:3], h("004125"))
            self.assertEqual(pdu[3], 16 + 1 + len(user) + 1 + 32)  # the totlen of docs/04 4.3
            self.assertEqual(len(pdu), 4 + pdu[3])
            self.assertEqual(pdu[4:20], nonce)
            self.assertEqual(pdu[20], len(user))  # ulen is the true length, not one more
            self.assertEqual(pdu[21:21 + len(user)], user)
            self.assertEqual(pdu[21 + len(user)], 32)
            self.assertEqual(pdu[22 + len(user):], mac)

    def test_allowlist_accepts_every_builder(self):
        check = h("2c94f6")
        for pdu in (
            requests.read_registers(2, 32000, 1),
            requests.challenge(0),
            requests.login(2, bytes(16), b"tester1", bytes(32)),
            requests.file_open(2),
            requests.file_read(2, 0x0F, 46, check),
            requests.file_close(2, 0x0F, check),
        ):
            self.assertTrue(requests.is_allowed(pdu), pdu.hex())

    def test_allowlist_rejects_write_and_other_shapes(self):
        rejected = [
            h("0206 7d50 0001"),  # fc6, write a single register
            h("0210 7d50 0001 02 0001"),  # fc16, write multiple registers
            h("024107 04 00000000"),  # 0x41 / 07
            h("024110 00"),  # 0x41 / 10
            h("024126 00"),  # 0x41 / 26 password change
            h("02410b 00"),  # 0x41 / 0B
            h("024108 00"),  # 0x41 / 08
            h("024133 00"),  # 0x41 / 33
            h("024135 00"),  # 0x41 / 35
            h("024104 02 0f00"),  # 0x41 / 04
            h("024105 02 1000"),  # the open of another file type
            h("024106 06 10 0000 2c94f6"),  # the read of another file type
            h("024105 03 0f00"),  # a totlen that does not match
            h("0041240200"),  # a malformed challenge
            h("02037d50 0000"),  # fc3 with count 0
            h("02037d50 007e"),  # fc3 with count 126
        ]
        bad_login = bytearray(requests.login(0, bytes(16), b"tester1", bytes(32)))
        bad_login[20] += 1  # a ulen one too long
        rejected.append(bytes(bad_login))
        for pdu in rejected:
            self.assertFalse(requests.is_allowed(pdu), pdu.hex())

    def test_no_other_module_writes_to_a_connection(self):
        # Connection.request alone may write to the dongle; it checks the allowlist.
        allowed = {("session.py", "write"), ("receiver.py", "write")}
        found = set()
        for path in SRC.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr in {"write", "writelines", "send", "sendall", "sendto"}:
                        found.add((path.name, node.func.attr))
        self.assertEqual(found, allowed)


class ConnectionGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_disallowed_request_writes_nothing(self):
        from dearstick.session import Connection

        class Writer:
            def __init__(self):
                self.data = b""

            def write(self, b):
                self.data += b

            async def drain(self):
                pass

        w = Writer()
        conn = Connection(asyncio.StreamReader(), w, timeout=0.1)
        for pdu in (h("02067d500001"), h("02410704 00000000"), h("024126 00")):
            with self.assertRaises(Exception) as caught:
                await conn.request(pdu)
            self.assertIsInstance(caught.exception, ValueError)
        self.assertEqual(w.data, b"")


class AuthTests(unittest.TestCase):
    def test_mac_per_docs(self):
        pw, ch = b"synthetic-password", bytes(range(16, 32))
        want = hmac.new(hashlib.sha256(pw).digest(), ch, hashlib.sha256).digest()
        self.assertEqual(auth.login_mac(pw, ch), want)

    def test_challenge_both_lengths(self):
        ch = bytes(range(16))
        self.assertEqual(auth.parse_challenge(h("00412411") + ch + h("01")), ch)
        self.assertEqual(auth.parse_challenge(h("01412410") + ch), ch)
        with self.assertRaises(auth.AuthError):
            auth.parse_challenge(h("00412410") + ch[:8])

    def test_login_status_parsed_by_len(self):
        self.assertEqual(auth.parse_login_status(h("0041252200") + bytes(33)), 0)
        self.assertEqual(auth.parse_login_status(h("0241250101")), 1)
        with self.assertRaises(auth.AuthError):
            auth.parse_login_status(h("00412500"))


class RegisterTests(unittest.TestCase):
    def test_signed_and_scaled(self):
        block = next(b for b in registers.BLOCKS if b.name == "grid_status")
        data = (5001).to_bytes(2, "big") + (9812).to_bytes(2, "big") + (-45).to_bytes(2, "big", signed=True) + (3000).to_bytes(2, "big")
        self.assertEqual(
            registers.decode_block(block, data),
            {"grid_frequency_hz": 50.01, "efficiency_pct": 98.12, "inverter_temperature_c": -4.5, "insulation_resistance_mohm": 3.0},
        )

    def test_wrong_byte_count(self):
        with self.assertRaises(ValueError):
            registers.decode_block(registers.BLOCKS[0], b"\x00")


class Mb02Tests(unittest.TestCase):
    def test_decode_synthetic_file(self):
        perf = mb02.decode(build_mb02(1000, records=60))
        self.assertEqual(perf.counter, 1000)
        self.assertEqual(len(perf.records), 60)
        self.assertEqual([r.seq for r in perf.records[:3]], [1000, 999, 998])
        for rec in (perf.records[0], perf.records[59]):
            self.assertEqual(rec.values, record_values(rec.seq))
            self.assertEqual(rec.time, record_time(rec.seq).isoformat())

    def test_whole_file_keeps_the_oldest_record(self):
        # docs/07 7.1: a 12-byte header, then whole records up to file-length.
        data = build_mb02(5, records=5)
        self.assertEqual(len(data), 12 + 5 * 200)
        perf = mb02.decode(data)
        self.assertEqual([r.seq for r in perf.records], [5, 4, 3, 2, 1])
        self.assertEqual(perf.records[-1].values, record_values(1))

    def test_partial_record_after_a_cut_is_ignored(self):
        perf = mb02.decode(build_mb02(1000, records=60, tail=94))
        self.assertEqual(len(perf.records), 60)

    def test_header_and_record_from_the_docs_tables(self):
        # Worked out by hand from docs/07 7.2 / 7.3: magic, counter LE at 4 and its copy at 8, record time LE at 0.
        for counter, raw in ((0x1234, "34120000"), (70000, "70110100"), (0x01020304, "04030201")):
            header = b"MB02" + h(raw) + h(raw)
            self.assertEqual(len(header), 12)
            first = h("2c5ef067") + h("0400") + bytes(194)  # 0x67f05e2c s = 2025-04-04T22:33:16
            second = h("005ef067") + h("0400") + bytes(194)
            perf = mb02.decode(header + first + second)
            self.assertEqual(perf.counter, counter)
            self.assertEqual([r.seq for r in perf.records], [counter, counter - 1])
            self.assertEqual(perf.records[0].time, "2025-04-04T22:33:16")
            self.assertEqual(perf.records[1].time, "2025-04-04T22:32:32")

    def test_time_is_the_wall_clock_without_a_zone(self):
        # docs/07 7.3: read as though it were UTC, it gives the local date and time; no zone rides along.
        for raw, text in ((0, "1970-01-01T00:00:00"), (0xFFFFFFFF, "2106-02-07T06:28:15")):
            rec = raw.to_bytes(4, "little") + bytes(196)
            perf = mb02.decode(b"MB02" + h("01000000") * 2 + rec)
            self.assertEqual(perf.records[0].time, text)

    def test_first_pages_only(self):
        data = build_mb02(1000, records=60)
        perf = mb02.decode(data[:738])  # three pages: the header, 3 records, and part of a fourth
        self.assertEqual([r.seq for r in perf.records], [1000, 999, 998])

    def test_young_file_has_fewer_records(self):
        self.assertEqual(len(mb02.decode(build_mb02(3)).records), 3)

    def test_signedness(self):
        def vals(seq):
            v = record_values(seq)
            v["inverter_temperature_c"] = -7.5
            v["device_status"] = 0xA000
            return v

        rec = mb02.decode(build_mb02(5, values_for=vals)).records[0]
        self.assertEqual(rec.values["inverter_temperature_c"], -7.5)
        self.assertEqual(rec.values["device_status"], 0xA000)

    def test_rejects_short_data_and_magic(self):
        good = build_mb02(10)
        with self.assertRaises(mb02.DecodeError):
            mb02.decode(good[:11])
        self.assertEqual(mb02.decode(good[:12]).records, ())
        with self.assertRaises(mb02.DecodeError):
            mb02.decode(b"MB01" + good[4:])


if __name__ == "__main__":
    unittest.main()
