import asyncio
import dataclasses
import unittest

from dearstick import registers
from dearstick.config import Settings
from dearstick.receiver import OutputError, Receiver

from .sim import SimDongle
from .synthetic import record_time

USER, PASSWORD = b"tester1", b"synthetic-password"


class _StubWriter:
    """A writer whose peer is allowed, for calling the accept callback directly."""

    def __init__(self):
        self.closed = False
        self.written: list[bytes] = []

    def get_extra_info(self, name):
        return ("127.0.0.1", 50000) if name == "peername" else None

    def write(self, data):
        self.written.append(data)

    async def drain(self):
        pass

    def close(self):
        self.closed = True

    async def wait_closed(self):
        pass


def settings(**kw) -> Settings:
    base = dict(
        listen="127.0.0.1",
        port=0,
        allow_from=frozenset({"127.0.0.1"}),
        poll_seconds=0.2,
        request_timeout=0.3,
        settle_seconds=0.0,
        user=USER,
        password=PASSWORD,
        history_minutes=60,
        login_retry_seconds=0.6,
        login_retry_max_seconds=5,
    )
    base.update(kw)
    return Settings(**base)


class ReceiverTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.lines: list[dict] = []
        self.receiver = None
        self.loop_errors: list[dict] = []
        asyncio.get_running_loop().set_exception_handler(lambda loop, ctx: self.loop_errors.append(ctx))

    async def asyncTearDown(self):
        if self.receiver is not None:
            await self.receiver.stop()

    async def start(self, s: Settings) -> int:
        self.receiver = Receiver(s, self.lines.append)
        return await self.receiver.start()

    async def run_sim(self, sim: SimDongle, port: int, seconds: float) -> None:
        task = asyncio.create_task(sim.run("127.0.0.1", port))
        await asyncio.sleep(seconds)
        sim.disconnect()
        await asyncio.wait_for(task, 2)
        self.assertEqual(sim.violations, [])

    def live(self):
        return [l for l in self.lines if l["type"] == "live"]

    def history(self):
        return [l for l in self.lines if l["type"] == "history"]

    async def test_live_and_history(self):
        port = await self.start(settings())
        sim = SimDongle()
        await self.run_sim(sim, port, 0.8)
        live = self.live()
        self.assertGreaterEqual(len(live), 2)
        first = live[0]
        self.assertNotIn("missing", first)
        self.assertEqual(first["pv1_voltage_v"], 412.3)
        self.assertEqual(first["pv1_current_a"], 5.12)
        self.assertEqual(first["dc_power_w"], 4200)
        self.assertEqual(first["inverter_temperature_c"], -4.5)
        self.assertEqual(first["total_energy_kwh"], 1234.56)
        self.assertEqual(first["phase_c_current_a"], -4.323)
        self.assertEqual((first["alarm_1"], first["alarm_2"], first["alarm_3"]), (1, 2, 3))
        hist = self.history()
        self.assertEqual(len(hist), sim.records)
        self.assertEqual([h["seq"] for h in hist], list(range(sim.counter - sim.records + 1, sim.counter + 1)))
        for h in hist:  # the record's own time (docs/07 7.3), never the host's
            self.assertEqual(h.get("time"), record_time(h["seq"]).isoformat())
            self.assertNotIn("t", h)
        self.assertEqual(sim.login_attempts, 1)
        self.assertEqual((sim.opens, sim.closes), (1, 1))

    async def test_second_read_emits_only_new_records(self):
        port = await self.start(settings())
        await self.run_sim(SimDongle(counter=500), port, 0.5)
        second = SimDongle(counter=503)
        await self.run_sim(second, port, 0.5)
        self.assertEqual([h["seq"] for h in self.history()][-3:], [501, 502, 503])
        self.assertEqual(len(self.history()), 60 + 3)
        self.assertEqual(second.pages_requested, [0, 1, 2])  # just the pages holding the new records

    async def test_damaged_header_does_not_reset_what_was_read(self):
        port = await self.start(settings())
        await self.run_sim(SimDongle(counter=500), port, 0.5)
        second = SimDongle(counter=503, garble_page0=1)  # page 0 arrives damaged one time; the close CRC catches it
        await self.run_sim(second, port, 0.5)
        seqs = [h["seq"] for h in self.history()]
        self.assertEqual(len(seqs), len(set(seqs)), "a record was written twice")
        self.assertEqual(seqs[-3:], [501, 502, 503])
        self.assertEqual(second.opens, 2)

    async def test_connection_lost_during_login_backs_off(self):
        port = await self.start(settings(login_retry_seconds=5))
        first = SimDongle(login="drop")  # closes the connection as the login arrives
        await self.run_sim(first, port, 0.4)
        second = SimDongle()
        await self.run_sim(second, port, 0.4)
        self.assertEqual((first.login_attempts, second.login_attempts), (1, 0))
        self.assertTrue(self.live())
        self.assertEqual(self.loop_errors, [])

    async def test_connection_lost_during_the_challenge_backs_off(self):
        port = await self.start(settings(login_retry_seconds=5))
        first = SimDongle()
        first.on_challenge = first.disconnect  # closes ahead of the challenge reply
        await self.run_sim(first, port, 0.4)
        second = SimDongle()
        await self.run_sim(second, port, 0.4)
        challenges = [p for p in first.received + second.received if p[1:3] == b"\x41\x24"]
        self.assertEqual((len(challenges), first.login_attempts + second.login_attempts), (1, 0))
        self.assertTrue(self.live())
        self.assertEqual(self.loop_errors, [])

    async def test_replaced_while_the_login_is_unanswered_backs_off(self):
        port = await self.start(settings(login_retry_seconds=5, request_timeout=1.0))
        first = SimDongle(login="silent")
        with self.assertLogs("dearstick", level="INFO") as logs:
            task = asyncio.create_task(first.run("127.0.0.1", port))
            for _ in range(100):
                if first.login_attempts:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(first.login_attempts, 1)
            second = SimDongle(login="silent")  # reconnects ahead of the first login's timeout
            await self.run_sim(second, port, 0.5)
        first.disconnect()
        await asyncio.wait_for(task, 2)
        self.assertEqual((first.login_attempts, second.login_attempts), (1, 0))
        self.assertGreater(self.fc3_count(second), 0)  # live readings continue meanwhile
        self.assertEqual(self.loop_errors, [])
        waits = [line for line in logs.output if "login waits out an earlier attempt's backoff" in line]
        self.assertEqual(len(waits), 1, "the held-back login was not reported once")

    async def test_replaced_session_stops_even_without_its_cancel(self):
        port = await self.start(settings(settle_seconds=0.3))
        sim = SimDongle()
        task = asyncio.create_task(sim.run("127.0.0.1", port))
        await asyncio.wait_for(sim.connected.wait(), 1)
        await asyncio.sleep(0.1)
        newer = asyncio.create_task(asyncio.sleep(5))  # standing in for a newer connection whose cancel went missing
        self.addCleanup(newer.cancel)
        self.receiver._active = newer
        await asyncio.sleep(0.6)
        closed_by_receiver = task.done()  # the replaced session ended, closing its connection
        sim.disconnect()
        await asyncio.wait_for(task, 2)
        self.assertTrue(closed_by_receiver, "the replaced session kept its connection open")
        self.assertEqual([p for p in sim.received if p[1] == 0x41], [])  # not so much as a challenge
        self.assertEqual(self.lines, [])
        self.assertEqual(sim.opens, 0)

    async def test_replaced_during_a_read_stops_the_transfer(self):
        port = await self.start(settings())
        newer = asyncio.create_task(asyncio.sleep(5))
        self.addCleanup(newer.cancel)
        sim = SimDongle(on_page={3: lambda: setattr(self.receiver, "_active", newer)})
        await self.run_sim(sim, port, 0.5)
        self.assertEqual(sim.pages_requested, [0, 1, 2, 3])  # no page request after the replacement
        self.assertEqual((sim.opens, sim.closes), (1, 1))  # the file still gets closed
        self.assertEqual(self.history(), [])

    async def test_replaced_after_the_last_page_writes_no_history(self):
        port = await self.start(settings())
        newer = asyncio.create_task(asyncio.sleep(5))
        self.addCleanup(newer.cancel)
        sim = SimDongle()
        sim.on_page = {sim.pages - 1: lambda: setattr(self.receiver, "_active", newer)}
        await self.run_sim(sim, port, 0.5)
        self.assertEqual(sim.pages_requested, list(range(sim.pages)))  # the read itself went through
        self.assertEqual((sim.opens, sim.closes), (1, 1))
        self.assertEqual(self.history(), [])
        self.assertIsNone(self.receiver.last_seq)

    async def test_new_connection_mid_transfer_replaces_the_old_one(self):
        port = await self.start(settings(poll_seconds=5))  # without the cancel the old one would linger 5 s
        second = SimDongle()
        started: list[asyncio.Task] = []
        first = SimDongle(on_page={3: lambda: started.append(asyncio.create_task(second.run("127.0.0.1", port)))})
        task = asyncio.create_task(first.run("127.0.0.1", port))
        await asyncio.sleep(0.6)
        first_closed = task.done()  # the receiver closed the old connection as the new one arrived
        first.disconnect()
        second.disconnect()
        await asyncio.wait_for(task, 2)
        await asyncio.wait_for(started[0], 2)
        self.assertTrue(first_closed, "the old connection stayed open after the new one arrived")
        self.assertEqual((first.opens, first.closes), (1, 1))  # the cancelled transfer closed its file all the same
        self.assertLess(len(first.pages_requested), first.pages)  # the old transfer halted at once
        seqs = [h["seq"] for h in self.history()]
        self.assertEqual(sorted(seqs), list(range(second.counter - second.records + 1, second.counter + 1)))
        self.assertEqual((second.opens, second.closes), (1, 1))
        self.assertEqual(first.violations + second.violations, [])
        self.assertEqual(self.loop_errors, [])

    async def test_cancelling_serve_forever_returns_with_a_session_active(self):
        self.receiver = Receiver(settings(port=0), self.lines.append)
        serve = asyncio.create_task(self.receiver.serve_forever())
        await asyncio.sleep(0.1)
        port = self.receiver._server.sockets[0].getsockname()[1]
        sim = SimDongle()
        task = asyncio.create_task(sim.run("127.0.0.1", port))
        await asyncio.sleep(0.4)
        serve.cancel()
        done, _ = await asyncio.wait({serve}, timeout=2)
        returned = serve in done
        sim.disconnect()
        await asyncio.wait_for(task, 2)
        self.assertTrue(returned, "serve_forever kept running after its cancel (Ctrl-C would hang)")

    async def test_an_output_failure_ends_serving(self):
        def failing(line: dict) -> None:
            raise OSError(28, "No space left on device")

        self.receiver = Receiver(settings(), failing)
        serve = asyncio.create_task(self.receiver.serve_forever())
        await asyncio.sleep(0.1)
        port = self.receiver._server.sockets[0].getsockname()[1]
        sim = SimDongle()
        task = asyncio.create_task(sim.run("127.0.0.1", port))
        try:
            await asyncio.wait_for(serve, 2)
            outcome = "returned"
        except OutputError:
            outcome = "OutputError"
        except asyncio.TimeoutError:
            outcome = "still serving"
        sim.disconnect()
        await asyncio.wait_for(task, 2)
        self.assertEqual(outcome, "OutputError")
        self.assertEqual(self.loop_errors, [])

    async def test_writing_to_a_closed_stream_ends_serving_too(self):
        def closed(line: dict) -> None:
            raise ValueError("I/O operation on closed file.")

        self.receiver = Receiver(settings(), closed)
        port = await self.receiver.start()
        sim = SimDongle()
        task = asyncio.create_task(sim.run("127.0.0.1", port))
        await asyncio.wait_for(task, 2)
        self.assertTrue(self.receiver._failed.done(), "the failed write did not end serving")
        self.assertIsInstance(self.receiver._failed.exception(), OutputError)
        self.assertEqual(self.loop_errors, [])

    async def test_an_output_failure_is_kept_inside_the_session(self):
        def failing(line: dict) -> None:
            raise OSError(32, "Broken pipe")

        self.receiver = Receiver(settings(), failing)
        port = await self.receiver.start()  # no serve_forever, so nothing cancels the session for it
        sim = SimDongle()
        task = asyncio.create_task(sim.run("127.0.0.1", port))
        await asyncio.wait_for(task, 2)  # the session ended, closing the connection
        self.assertIsInstance(self.receiver._failed.exception(), OutputError)
        self.assertEqual(self.loop_errors, [])  # no unhandled exception out of the connection task

    async def test_a_stopped_session_ends_even_without_its_cancel(self):
        port = await self.start(settings(settle_seconds=0.3))
        sim = SimDongle()
        task = asyncio.create_task(sim.run("127.0.0.1", port))
        await asyncio.wait_for(sim.connected.wait(), 1)
        await asyncio.sleep(0.1)
        self.receiver._stopping = True  # stop() ran, but the cancel it sent this session went missing
        await asyncio.sleep(0.6)
        closed_by_receiver = task.done()
        sim.disconnect()
        await asyncio.wait_for(task, 2)
        self.assertTrue(closed_by_receiver, "the stopped session kept its connection open")
        self.assertEqual(sim.received, [])  # not one request

    async def test_a_connection_whose_callback_runs_after_stop_is_closed(self):
        await self.start(settings(settle_seconds=2.0))  # the default: a session would sit through 2 s first
        await self.receiver.stop()  # e.g. Ctrl-C with the accept callback still queued
        stub = _StubWriter()
        late = asyncio.create_task(self.receiver._on_connect(asyncio.StreamReader(), stub))
        self.addCleanup(late.cancel)
        await asyncio.sleep(0.3)
        self.assertEqual(stub.written, [])  # not one request
        self.assertTrue(stub.closed)
        self.assertTrue(late.done())

    def fc3_count(self, sim: SimDongle) -> int:
        return sum(1 for p in sim.received if p[1] == 0x03)

    async def test_replaced_during_the_last_register_read_emits_nothing(self):
        port = await self.start(settings())
        newer = asyncio.create_task(asyncio.sleep(5))
        self.addCleanup(newer.cancel)
        sim = SimDongle(on_fc3={registers.BLOCKS[-1].address: lambda: setattr(self.receiver, "_active", newer)})
        await self.run_sim(sim, port, 0.5)
        self.assertEqual(self.fc3_count(sim), len(registers.BLOCKS))  # each block was read
        self.assertEqual(self.lines, [])  # but the reading never gets written
        self.assertEqual(sim.opens, 0)  # and no history read begins

    def relogin_settings(self) -> Settings:
        return settings(poll_seconds=0.05, history_minutes=0.5 / 60)  # ten polls per history interval

    async def test_a_file_that_stops_opening_triggers_one_new_login(self):
        port = await self.start(self.relogin_settings())
        sim = SimDongle(forget_login_after_closes={1, 3})  # the login lapses after the first read and the third
        await self.run_sim(sim, port, 2.8)  # margin under load: later reads cannot add a login (nothing lapses after close 4)
        self.assertEqual(sim.login_attempts, 3)  # at connect, then again after each refused open, not per poll
        opens_sent = sum(1 for p in sim.received if p[1] == 0x41 and p[2] == 0x05)
        self.assertGreaterEqual(opens_sent, 5)  # two of those refused while the login had lapsed
        self.assertEqual(len(self.history()), sim.records)  # each record a single time

    async def test_an_open_that_keeps_failing_draws_one_new_login_only(self):
        port = await self.start(self.relogin_settings())
        sim = SimDongle(open_refuse=0x06)  # refused for a reason that a new login does not change
        await self.run_sim(sim, port, 1.7)
        self.assertGreaterEqual(sim.opens, 3)
        self.assertEqual(sim.login_attempts, 2)

    async def test_a_refused_page_draws_no_new_login(self):
        port = await self.start(self.relogin_settings())
        sim = SimDongle(early_03={5: 6})  # the open works, page 5 refuses on every attempt
        await self.run_sim(sim, port, 1.7)
        self.assertGreaterEqual(sim.opens, 4)  # at least two reads, with two attempts apiece
        self.assertEqual(sim.login_attempts, 1)

    async def test_replaced_before_a_reread_sends_no_second_open(self):
        port = await self.start(settings())
        newer = asyncio.create_task(asyncio.sleep(5))
        self.addCleanup(newer.cancel)
        sim = SimDongle(corrupt_crc=1)  # the first attempt ends in a CRC mismatch, which calls for a reread
        sim.on_page = {sim.pages - 1: lambda: setattr(self.receiver, "_active", newer)}
        await self.run_sim(sim, port, 0.5)
        self.assertEqual((sim.opens, sim.closes), (1, 1))
        self.assertEqual(self.history(), [])

    async def test_replaced_during_live_polling_stops_at_once(self):
        port = await self.start(settings())
        newer = asyncio.create_task(asyncio.sleep(5))
        self.addCleanup(newer.cancel)
        sim = SimDongle(on_fc3={32000: lambda: setattr(self.receiver, "_active", newer)})  # block one
        await self.run_sim(sim, port, 0.5)
        self.assertEqual(self.lines, [])
        self.assertEqual(self.fc3_count(sim), 1)  # no further register requests
        self.assertEqual(sim.opens, 0)

    async def test_replaced_while_the_challenge_is_outstanding_sends_no_login(self):
        port = await self.start(settings())
        newer = asyncio.create_task(asyncio.sleep(5))
        self.addCleanup(newer.cancel)
        sim = SimDongle(on_challenge=lambda: setattr(self.receiver, "_active", newer))
        await self.run_sim(sim, port, 0.5)
        self.assertEqual([p[2] for p in sim.received if p[1] == 0x41], [0x24])  # the challenge, and no login
        self.assertEqual(sim.login_attempts, 0)
        self.assertTrue(self.receiver.login_state.due())
        self.assertEqual(self.lines, [])

    async def test_replaced_during_login_ignores_the_answer_but_counts_the_attempt(self):
        port = await self.start(settings())
        newer = asyncio.create_task(asyncio.sleep(5))
        self.addCleanup(newer.cancel)
        sim = SimDongle(login=1, on_login=lambda: setattr(self.receiver, "_active", newer))
        await self.run_sim(sim, port, 0.5)
        self.assertIsNone(self.receiver.login_state.refused_status)  # the refusal landed on a replaced session
        self.assertFalse(self.receiver.login_state.due())  # the login went out, so the backoff runs
        self.assertEqual(self.lines, [])
        self.assertEqual(self.fc3_count(sim), 0)

    async def test_late_reply_is_never_taken_for_the_next_request(self):
        port = await self.start(settings(request_timeout=0.15))
        # alarm_1's late reply lands during alarm_2's wait; it must not become alarm_2's answer.
        sim = SimDongle(late_reply={32008: 0.25, 32009: 0.3})
        await self.run_sim(sim, port, 0.9)
        first = self.live()[0]
        self.assertIn("alarm_1", first["missing"])
        self.assertIn("alarm_2", first["missing"])
        self.assertEqual(first["alarm_3"], 3)
        for line in self.live():
            for key, want in (("alarm_1", 1), ("alarm_2", 2), ("alarm_3", 3)):
                if key in line:
                    self.assertEqual(line[key], want)

    async def test_announcement_with_a_pending_serial_is_skipped(self):
        port = await self.start(settings())
        sim = SimDongle(announce_every=1, announce_same_serial=True)
        await self.run_sim(sim, port, 0.5)
        self.assertTrue(self.live(), "no live reading came through")
        first = self.live()[0]
        self.assertNotIn("missing", first)
        self.assertEqual(len(self.history()), sim.records)

    async def test_unit_0_announcement_with_a_pending_serial_is_skipped(self):
        port = await self.start(settings())
        sim = SimDongle(announce_every=1, announce_same_serial=True, announce_unit=0)  # docs/02 2.4
        await self.run_sim(sim, port, 0.5)
        self.assertTrue(self.live(), "no live reading came through")
        self.assertNotIn("missing", self.live()[0])
        self.assertEqual(len(self.history()), sim.records)

    async def test_peer_outside_allow_from_gets_nothing(self):
        port = await self.start(settings())
        stranger = SimDongle(local_addr=("127.0.0.2", 0))
        await self.run_sim(stranger, port, 0.5)
        self.assertEqual(stranger.received, [])
        self.assertEqual(self.lines, [])
        owner = SimDongle()
        await self.run_sim(owner, port, 0.5)
        self.assertTrue(self.live())
        self.assertEqual(owner.login_attempts, 1)

    async def test_refused_login_is_not_retried(self):
        port = await self.start(settings(login_retry_seconds=0.1))
        sim = SimDongle(login=1)
        await self.run_sim(sim, port, 0.8)
        sim2 = SimDongle(login=1)
        with self.assertLogs("dearstick", level="INFO") as logs:
            await self.run_sim(sim2, port, 0.5)
        self.assertEqual(sim.login_attempts + sim2.login_attempts, 1)
        self.assertTrue(self.live())
        self.assertEqual(self.history(), [])
        self.assertEqual(sim.opens + sim2.opens, 0)
        self.assertFalse([line for line in logs.output if "backoff" in line])  # refused rather than waiting

    async def test_unanswered_login_backs_off(self):
        port = await self.start(settings(login_retry_seconds=0.6))
        sim = SimDongle(login="silent")
        await self.run_sim(sim, port, 1.4)
        self.assertEqual(sim.login_attempts, 2)  # at connect, then again after 0.6 s
        self.assertTrue(self.live())

    async def test_without_account_only_fc3_is_sent(self):
        port = await self.start(settings(user=None, password=None))
        sim = SimDongle()
        await self.run_sim(sim, port, 0.5)
        self.assertTrue(sim.received)
        self.assertTrue(all(p[1] == 0x03 for p in sim.received))
        self.assertTrue(self.live())

    async def test_wrong_password_is_status_not_loop(self):
        port = await self.start(settings(password=b"wrong"))
        sim = SimDongle()  # verifies the MAC, answering status 1
        await self.run_sim(sim, port, 0.6)
        self.assertEqual(sim.login_attempts, 1)
        self.assertEqual(self.receiver.login_state.refused_status, 1)

    async def test_empty_allow_from_refuses_to_start(self):
        with self.assertRaises(ValueError):
            await self.start(dataclasses.replace(settings(), allow_from=frozenset()))


if __name__ == "__main__":
    unittest.main()
