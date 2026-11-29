import asyncio
import os
import socket
import struct
import tempfile
import unittest
from unittest import mock

from dearstick import config
from dearstick.config import Settings
from dearstick.doctor import Doctor, close_unclaimed
from dearstick.receiver import OutputError

from .sim import SimDongle, free_port

USER, PASSWORD = b"tester1", b"synthetic-password"


class DoctorTests(unittest.IsolatedAsyncioTestCase):
    async def doctor(self, sim: SimDongle | None, **kw):
        base = dict(listen="127.0.0.1", port=free_port(), allow_from=frozenset({"127.0.0.1"}),
                    request_timeout=0.3, user=USER, password=PASSWORD)
        base.update(kw)
        s = Settings(**base)
        out: list[str] = []
        doc = Doctor(s, out=out.append, wait=1.0, sniff=0.2)
        task = asyncio.create_task(doc.run())
        if sim is not None:
            await asyncio.sleep(0.1)
            sim_task = asyncio.create_task(sim.run("127.0.0.1", s.port))
        code = await asyncio.wait_for(task, 5)
        if sim is not None:
            sim.disconnect()
            await asyncio.wait_for(sim_task, 2)
            self.assertEqual(sim.violations, [])
        return code, "\n".join(out)

    async def test_all_steps_pass(self):
        sim = SimDongle()
        code, text = await self.doctor(sim)
        self.assertEqual(code, 0, text)
        self.assertIn("MB02", text)
        self.assertEqual((sim.opens, sim.closes), (1, 1))

    async def test_a_second_connection_is_closed_unanswered(self):
        port = free_port()
        s = Settings(listen="127.0.0.1", port=port, allow_from=frozenset({"127.0.0.1"}), request_timeout=0.3,
                     user=USER, password=PASSWORD)
        doc = Doctor(s, out=lambda line: None, wait=1.0, sniff=0.2)
        task = asyncio.create_task(doc.run())
        await asyncio.sleep(0.1)
        first, second = SimDongle(), SimDongle()
        tasks = [asyncio.create_task(first.run("127.0.0.1", port)), asyncio.create_task(second.run("127.0.0.1", port))]
        await asyncio.wait_for(task, 5)
        done, _ = await asyncio.wait(tasks, timeout=1)  # the doctor had closed both connections when it returned
        for sim in (first, second):
            sim.disconnect()
        await asyncio.wait(tasks, timeout=2)
        self.assertEqual(len(done), 2, "a connection the doctor did not diagnose stayed open")
        self.assertEqual(sorted(bool(sim.received) for sim in (first, second)), [False, True])  # one of them got nothing

    async def test_a_connection_accepted_as_the_wait_expires_is_closed(self):
        port = free_port()
        s = Settings(listen="127.0.0.1", port=port, allow_from=frozenset({"127.0.0.1"}), request_timeout=0.3)
        doc = Doctor(s, out=lambda line: None, wait=5, sniff=0.2)
        real_wait_for = asyncio.wait_for
        client: list = []

        async def expires_as_one_arrives(aw, timeout):
            aw = asyncio.ensure_future(aw)
            client.extend(await asyncio.open_connection("127.0.0.1", port))
            for _ in range(100):  # until the doctor's accept() has picked it up
                if aw.done():
                    break
                await asyncio.sleep(0.01)
            aw.cancel()
            raise asyncio.TimeoutError  # the deadline fires at the same moment

        with mock.patch.object(asyncio, "wait_for", expires_as_one_arrives):
            code = await doc.run()
        try:
            data = await real_wait_for(client[0].read(), 1)
            outcome = "closed" if data == b"" else "data"
        except asyncio.TimeoutError:
            outcome = "left open"
        client[1].close()
        self.assertEqual(code, 1)  # "no connection arrived"
        self.assertEqual(outcome, "closed")

    async def test_a_connection_at_the_deadline_is_closed(self):
        class Writer:
            closed = False

            def close(self):
                self.closed = True

        arrived = asyncio.get_running_loop().create_future()
        writer = Writer()
        arrived.set_result((None, writer))  # accepted in the very moment the wait gave up
        close_unclaimed(arrived)
        self.assertTrue(writer.closed)
        pending = asyncio.get_running_loop().create_future()
        close_unclaimed(pending)
        self.assertTrue(pending.cancelled())  # so accept() closes whatever arrives later

    async def test_a_reset_before_the_first_byte_is_named(self):
        port = free_port()
        s = Settings(listen="127.0.0.1", port=port, allow_from=frozenset({"127.0.0.1"}), request_timeout=0.3)
        out: list[str] = []
        task = asyncio.create_task(Doctor(s, out=out.append, wait=2, sniff=1).run())
        await asyncio.sleep(0.1)
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        await asyncio.sleep(0.1)
        sock = writer.get_extra_info("socket")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # the close sends a reset
        writer.transport.abort()
        try:
            code = await asyncio.wait_for(task, 3)
        except OSError as exc:
            code = f"raised {type(exc).__name__}"
        self.assertEqual(code, 1)
        self.assertIn("the connection went away before anything arrived", "\n".join(out))

    async def test_a_failing_first_progress_line_still_closes_the_listener(self):
        port = free_port()
        s = Settings(listen="127.0.0.1", port=port, allow_from=frozenset({"127.0.0.1"}))

        def broken(line: str) -> None:
            raise OutputError("cannot write output: [Errno 32] Broken pipe")

        with self.assertRaises(OutputError):
            await Doctor(s, out=broken, wait=5).run()
        try:
            _, w = await asyncio.open_connection("127.0.0.1", port)
            w.close()
            outcome = "still listening"
        except OSError:
            outcome = "closed"
        self.assertEqual(outcome, "closed")

    async def test_no_connection(self):
        code, text = await self.doctor(None)
        self.assertEqual(code, 1)
        self.assertIn("no connection arrived", text)

    async def test_tls_is_named(self):
        code, text = await self.doctor(SimDongle(tls=True))
        self.assertEqual(code, 1)
        self.assertIn("TLS", text)
        self.assertIn("docs/08", text)

    async def test_refused_login_is_not_retried(self):
        sim = SimDongle(login=1)
        code, text = await self.doctor(sim)
        self.assertEqual(code, 1)
        self.assertIn("status 1", text)
        self.assertEqual(sim.login_attempts, 1)
        self.assertEqual(sim.opens, 0)

    async def test_unanswered_login(self):
        sim = SimDongle(login="silent")
        code, text = await self.doctor(sim)
        self.assertEqual(code, 1)
        self.assertIn("went unanswered", text)
        self.assertEqual(sim.login_attempts, 1)

    async def test_without_allow_from_nothing_is_sent(self):
        sim = SimDongle()
        code, text = await self.doctor(sim, allow_from=frozenset())
        self.assertEqual(code, 3)  # a step was skipped
        self.assertIn("if 127.0.0.1 is the dongle, put it in allow_from", text)
        self.assertIn("plaintext", text)  # the passive TLS check runs regardless
        self.assertEqual(sim.received, [])

    async def test_history_disabled_sends_no_login(self):
        sim = SimDongle()
        code, text = await self.doctor(sim, history=False)
        self.assertEqual(code, 3)  # a step was skipped
        self.assertIn("history is disabled", text)
        self.assertTrue(sim.received)
        self.assertTrue(all(p[1] == 0x03 for p in sim.received))

    async def test_close_crc_mismatch_is_a_failure(self):
        sim = SimDongle(corrupt_crc=2)
        code, text = await self.doctor(sim)
        self.assertEqual(code, 1, text)
        self.assertIn("CRC", text)
        self.assertNotIn("all steps passed", text)
        self.assertEqual((sim.opens, sim.closes), (2, 2))  # serve rereads, then the report

    async def test_outside_allow_from_gets_no_request(self):
        sim = SimDongle()
        code, text = await self.doctor(sim, allow_from=frozenset({"192.0.2.10"}))
        self.assertEqual(code, 1)
        self.assertIn("not in allow_from", text)
        self.assertEqual(sim.received, [])

    async def test_user_without_password_is_named(self):
        sim = SimDongle()
        code, text = await self.doctor(sim, password=None)
        self.assertEqual(code, 3)  # a step was skipped
        self.assertIn("a user is set but no password", text)
        self.assertEqual(sim.login_attempts, 0)

    async def test_fc3_reply_without_data_fails(self):
        sim = SimDongle(fc3_empty=True)
        code, text = await self.doctor(sim)
        self.assertEqual(code, 1, text)
        self.assertIn("without the register data", text)
        self.assertEqual(sim.login_attempts, 0)

    async def test_open_refusal_is_explained(self):
        sim = SimDongle(open_refuse=0x06)
        code, text = await self.doctor(sim)
        self.assertEqual(code, 1)
        self.assertIn("exception 06", text)
        self.assertIn("docs/05 5.2", text)


class ConfigTests(unittest.TestCase):
    def test_inline_password_is_rejected(self):
        with self.assertRaisesRegex(config.ConfigError, "password_file or DEARSTICK_PASSWORD"):
            config.from_dict({"login": {"user": "tester1", "password": "x"}}, {})

    def test_unknown_key(self):
        with self.assertRaises(config.ConfigError):
            config.from_dict({"receiver": {"allow-from": ["192.0.2.10"]}}, {})

    def test_password_sources_and_repr(self):
        s = config.from_dict({"login": {"user": "tester1"}}, {"DEARSTICK_PASSWORD": "pw-from-env"})
        self.assertEqual(s.password, b"pw-from-env")
        self.assertNotIn("pw-from-env", repr(s))
        with tempfile.NamedTemporaryFile("wb", delete=False) as f:
            f.write(b"pw-from-file\n")
        try:
            s = config.from_dict({"login": {"user": "tester1", "password_file": f.name}}, {})
            self.assertEqual(s.password, b"pw-from-file")
        finally:
            os.unlink(f.name)

    def test_allow_from_is_validated_and_normalized(self):
        s = config.from_dict({"receiver": {"allow_from": ["192.0.2.10", "2001:db8::0:1", "::ffff:192.0.2.11"]}}, {})
        self.assertEqual(s.allow_from, frozenset({"192.0.2.10", "2001:db8::1", "192.0.2.11"}))  # mapped, the way peers are
        with self.assertRaises(config.ConfigError):
            config.from_dict({"receiver": {"allow_from": ["dongle.example"]}}, {})

    def test_types_are_checked_not_coerced(self):
        for raw in (
            {"history": {"enabled": "false"}},
            {"login": {"user": 1234}},
            {"login": {"user": ""}},
            {"login": {"password_file": True}},
            {"output": {"path": False}},
            {"receiver": {"listen": 0}},
            {"receiver": {"listen": "a..b"}},  # would fail later on, inside the event loop
            {"receiver": {"listen": "receiver.example"}},
            {"login": {"password_file": "pass\x00word"}},
            {"output": {"path": "readings\x00.jsonl"}},
            {"receiver": {"allow_from": ["fe80::abcd%7"]}},  # the peer's scope never gets as far as the check
            {"receiver": {"allow_from": ["fe80::1%\x00"]}},
            {"receiver": {"listen": "fe80::1%" + "x" * 60}},  # getaddrinfo's IDNA step is the one that would raise
            {"receiver": {"allow_from": [True]}},
            {"receiver": {"allow_from": [3221225994]}},  # an int that ipaddress would accept
        ):
            try:
                config.from_dict(raw, {})
                outcome = "accepted"
            except config.ConfigError:
                outcome = "ConfigError"
            except Exception as exc:  # any other exception is a crash the CLI never reports
                outcome = f"raised {type(exc).__name__}"
            self.assertEqual(outcome, "ConfigError", str(raw))
        self.assertFalse(config.from_dict({"history": {"enabled": False}}, {}).history)
        for user in (1234, "u" * 40):  # checked even when the variable overrides the file
            with self.assertRaises(config.ConfigError, msg=repr(user)):
                config.from_dict({"login": {"user": user}}, {"DEARSTICK_USER": "tester2"})

    def test_environment_variables(self):
        with tempfile.NamedTemporaryFile("wb", delete=False) as f:
            f.write(b"pw-from-file\n")
        try:
            raw = {"login": {"user": "tester1", "password_file": f.name}}
            s = config.from_dict(raw, {"DEARSTICK_PASSWORD": ""})  # empty is the same as unset
            self.assertEqual(s.password, b"pw-from-file")
            s = config.from_dict(raw, {"DEARSTICK_USER": "tester2"})
            self.assertEqual(s.user, b"tester2")
            s = config.from_dict(raw, {"DEARSTICK_PASSWORD": "pw-from-env"})
            self.assertEqual(s.password, b"pw-from-env")  # the variable takes precedence
            with open(f.name, "wb") as g:
                g.write(b"\n")
            with self.assertRaisesRegex(config.ConfigError, "empty"):
                config.from_dict(raw, {})
        finally:
            os.unlink(f.name)

    def test_credentials_in_the_environment_are_taken_as_bytes(self):
        env = {"DEARSTICK_USER": "tester\udcff", "DEARSTICK_PASSWORD": "synthetic\udcfe"}  # non-UTF-8 bytes, the way os.environ holds them
        try:
            s = config.from_dict({}, env)
            outcome = (s.user, s.password)
        except Exception as exc:  # the message would reveal a byte of the value
            outcome = f"raised {type(exc).__name__}"
        self.assertEqual(outcome, (b"tester\xff", b"synthetic\xfe"))

    def test_a_configuration_nested_too_deep_is_a_config_error(self):
        for text in ("a = " + "[" * 100000 + "]" * 100000 + "\n",  # deep at parse time
                     "[receiver]\nallow_from = [{" + ".".join(["k"] * 10000) + " = 1}]\n"):  # deep only in the report
            with self.subTest(text=text[:20]):
                self.check_config_error(text)

    def check_config_error(self, text: str) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write(text)
        try:
            try:
                config.load(f.name, {})
                outcome = "accepted"
            except config.ConfigError:
                outcome = "ConfigError"
            except BaseException as exc:  # a RecursionError would end the CLI with a traceback
                outcome = f"raised {type(exc).__name__}"
        finally:
            os.unlink(f.name)
        self.assertEqual(outcome, "ConfigError")

    def test_ranges(self):
        with self.assertRaises(config.ConfigError):
            config.from_dict({"history": {"interval_minutes": 240}}, {})  # past the 180-minute maximum
        with self.assertRaises(config.ConfigError):
            config.from_dict({"receiver": {"poll_seconds": 1}}, {})

    def test_example_config_loads(self):
        path = os.path.join(os.path.dirname(__file__), "..", "examples", "dearstick.toml")
        s = config.load(path, {"DEARSTICK_PASSWORD": "x"})
        self.assertEqual(s.port, 27250)
        self.assertTrue(s.allow_from)


if __name__ == "__main__":
    unittest.main()
