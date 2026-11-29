import asyncio
import contextlib
import signal
import io
import os
import socket
import subprocess
import sys
import tempfile
import unittest

from dearstick import cli

from .sim import SimDongle, free_port

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")


class CliTests(unittest.TestCase):
    def run_serve(self, toml: str, directory: str):
        path = os.path.join(directory, "dearstick.toml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(toml)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                code = cli.main(["serve", "-c", path])
            except Exception as exc:  # anything escaping main() is this test's failure, not an error
                code = f"raised {type(exc).__name__}"
        return code, err.getvalue()

    def test_unwritable_output_is_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            code, err = self.run_serve(f'[receiver]\nallow_from = ["192.0.2.10"]\n[output]\npath = "{d}"\n', d)
        self.assertEqual(code, 1)  # the output path names a directory
        self.assertIn("cannot open", err)

    def test_empty_allow_from_creates_no_output_file(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "readings.jsonl")
            code, err = self.run_serve(f'[output]\npath = "{out}"\n', d)
            created = os.path.exists(out)
        self.assertEqual(code, 2)
        self.assertIn("allow_from is empty", err)
        self.assertFalse(created)


    def test_doctor_on_a_busy_port_says_cannot_listen(self):
        with socket.socket() as busy, tempfile.TemporaryDirectory() as d:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            port = busy.getsockname()[1]
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[receiver]\nlisten = "127.0.0.1"\nport = {port}\n')
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                try:
                    code = cli.main(["doctor", "-c", cfg, "--wait", "0"])
                except OSError as exc:
                    code = f"raised {type(exc).__name__}"
        self.assertEqual(code, 1)
        self.assertIn("cannot listen", err.getvalue())


    def test_a_wait_that_is_not_a_number_of_seconds_is_a_usage_error(self):
        for value in ("nan", "inf", "-1", "soon"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = cli.main(["doctor", "--wait", value])
            self.assertEqual(code, 2, value)
            self.assertIn("is not a valid number of seconds", err.getvalue())


class CliProcessTests(unittest.TestCase):
    """The real process: exit statuses outlive interpreter shutdown."""

    def test_a_closed_output_pipe_exits_1(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[receiver]\nlisten = "127.0.0.1"\nport = {port}\nallow_from = ["127.0.0.1"]\n'
                        '[history]\nenabled = false\n')
            r, w = os.pipe()
            proc = subprocess.Popen([sys.executable, "-m", "dearstick", "serve", "-c", cfg], stdout=w,
                                    stderr=subprocess.PIPE, env=dict(os.environ, PYTHONPATH=SRC))
            os.close(w)
            os.close(r)  # nobody reads the output: the first line runs into a closed pipe
            try:
                asyncio.run(self.dongle(port))
                _, err = proc.communicate(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        self.assertEqual(proc.returncode, 1, err.decode(errors="replace"))
        self.assertIn(b"cannot write output", err)
        self.assertNotIn(b"Exception ignored", err)

    def test_doctor_on_a_closed_output_pipe_exits_1(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[receiver]\nlisten = "127.0.0.1"\nport = {free_port()}\nallow_from = ["127.0.0.1"]\n')
            r, w = os.pipe()
            os.close(r)  # no one reads the progress lines
            proc = subprocess.run([sys.executable, "-m", "dearstick", "doctor", "-c", cfg, "--wait", "0"], stdout=w,
                                  stderr=subprocess.PIPE, env=dict(os.environ, PYTHONPATH=SRC), timeout=20)
            os.close(w)
        self.assertEqual(proc.returncode, 1, proc.stderr.decode(errors="replace"))
        self.assertIn(b"cannot write output", proc.stderr)
        self.assertNotIn(b"cannot listen", proc.stderr)  # the port itself was fine
        self.assertNotIn(b"Exception ignored", proc.stderr)

    def test_serve_with_output_and_errors_both_closed_exits_1(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[receiver]\nlisten = "127.0.0.1"\nport = {port}\nallow_from = ["127.0.0.1"]\n'
                        '[history]\nenabled = false\n')
            r, w = os.pipe()
            proc = subprocess.Popen([sys.executable, "-m", "dearstick", "serve", "-c", cfg], stdout=w, stderr=w,
                                    env=dict(os.environ, PYTHONPATH=SRC))
            os.close(w)
            os.close(r)  # output and the error report both run into a closed pipe
            try:
                asyncio.run(self.dongle(port))
                proc.wait(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        self.assertEqual(proc.returncode, 1)

    def run_cli(self, args: list[str], *, stdout=None, stderr=None, timeout: float = 20) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "dearstick", *args], stdout=stdout, stderr=stderr,
                              env=dict(os.environ, PYTHONPATH=SRC), timeout=timeout)

    def closed_pipe(self) -> int:
        r, w = os.pipe()
        os.close(r)  # no one reads it
        self.addCleanup(os.close, w)
        return w

    def run_with_fd_closed(self, fd: int, args: list[str], timeout: float = 20, **kw) -> subprocess.CompletedProcess:
        """Start the CLI with fd 1 or 2 never opened, so Python sets sys.stdout / sys.stderr to None."""
        return subprocess.run(["sh", "-c", f'exec "$@" {fd}>&-', "sh", sys.executable, "-m", "dearstick", *args],
                              env=dict(os.environ, PYTHONPATH=SRC), timeout=timeout, **kw)

    def test_a_configuration_that_is_not_utf8_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "wb") as f:
                f.write(b"[receiver]\nlisten = \"\xff\xfe\"\n")
            proc = self.run_cli(["serve", "-c", cfg], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            closed = self.run_cli(["serve", "-c", cfg], stdout=subprocess.DEVNULL, stderr=self.closed_pipe())
        self.assertEqual(proc.returncode, 2, proc.stderr.decode(errors="replace"))
        self.assertIn(b"it is not UTF-8 text", proc.stderr)
        self.assertNotIn(b"0xff", proc.stderr.replace(os.fsencode(cfg), b""))  # the codec's message would quote that byte
        self.assertEqual(closed.returncode, 2)  # and not 120 from a dead stderr

    def test_a_toml_syntax_error_quotes_nothing_from_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write('[login]\npassword = "syn\x07thetic"\n')
            proc = self.run_cli(["serve", "-c", cfg], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 2, proc.stderr.decode(errors="replace"))
        self.assertIn(b"not valid TOML (at line 2, column", proc.stderr)
        self.assertNotIn(b"x07", proc.stderr.replace(os.fsencode(cfg), b""))  # a random temp path can carry it too

    def test_an_integer_past_the_conversion_limit_is_a_configuration_error(self):
        env = dict(os.environ, PYTHONPATH=SRC, PYTHONINTMAXSTRDIGITS="4300")  # the default limit, made explicit
        results = []
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write("[receiver]\nport = " + "9" * 5000 + "\n")
            for args in (["serve", "-c", cfg], ["doctor", "-c", cfg, "--wait", "0"]):
                for stderr in (subprocess.PIPE, self.closed_pipe()):
                    proc = subprocess.run([sys.executable, "-m", "dearstick", *args], stdout=subprocess.DEVNULL,
                                          stderr=stderr, env=env, timeout=20)
                    said = None if proc.stderr is None else b"a value cannot be converted" in proc.stderr
                    results.append((args[0], proc.returncode, said))
        self.assertEqual(results, [("serve", 2, True), ("serve", 2, None), ("doctor", 2, True), ("doctor", 2, None)])

    def test_a_path_the_locale_cannot_encode_is_a_configuration_error(self):
        env = dict(os.environ, PYTHONPATH=SRC, LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
        probe = subprocess.run([sys.executable, "-c", "import sys; print(sys.getfilesystemencoding())"],
                               env=env, capture_output=True, text=True, timeout=20)
        if probe.stdout.strip().lower().replace("-", "") == "utf8":
            self.skipTest("file names are always UTF-8 here")
        results = []
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            for key, toml in (("password_file", '[login]\nuser = "tester"\npassword_file = "pw-\u00e9"\n'),
                              ("path", '[output]\npath = "out-\u00e9.jsonl"\n')):
                with open(cfg, "w", encoding="utf-8") as f:
                    f.write(f'[receiver]\nport = {free_port()}\nallow_from = ["192.0.2.10"]\n{toml}')
                for stderr in (subprocess.PIPE, self.closed_pipe()):
                    try:
                        proc = subprocess.run([sys.executable, "-m", "dearstick", "serve", "-c", cfg], cwd=d,
                                              stdout=subprocess.DEVNULL, stderr=stderr, env=env, timeout=10)
                    except subprocess.TimeoutExpired:
                        results.append((key, "kept running", None))
                        continue
                    said = None if proc.stderr is None else b"cannot be encoded" in proc.stderr
                    results.append((key, proc.returncode, said))
        self.assertEqual(results, [("password_file", 2, True), ("password_file", 2, None),
                                   ("path", 2, True), ("path", 2, None)])

    def test_help_without_a_stdout_exits_0(self):
        proc = self.run_with_fd_closed(1, ["serve", "--help"], stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))

    def test_a_usage_error_without_a_stderr_exits_2(self):
        proc = self.run_with_fd_closed(2, ["doctor", "--bogus"], stdout=subprocess.DEVNULL)
        self.assertEqual(proc.returncode, 2)

    def test_doctor_without_a_stdout_refuses_to_run(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[receiver]\nlisten = "127.0.0.1"\nport = {free_port()}\nallow_from = ["127.0.0.1"]\n')
            proc = self.run_with_fd_closed(1, ["doctor", "-c", cfg, "--wait", "0"], stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 1)
        self.assertIn(b"cannot open standard output", proc.stderr)

    def test_serve_without_a_stdout_refuses_to_start(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[receiver]\nlisten = "127.0.0.1"\nport = {free_port()}\nallow_from = ["127.0.0.1"]\n')
            try:
                proc = self.run_with_fd_closed(1, ["serve", "-c", cfg], stderr=subprocess.PIPE, timeout=10)
            except subprocess.TimeoutExpired:
                self.fail("serve kept running with nowhere to write")
        self.assertEqual(proc.returncode, 1, proc.stderr.decode(errors="replace"))
        self.assertIn(b"cannot open standard output", proc.stderr)

    def test_without_a_stderr_errors_stay_out_of_the_json_lines(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write("[no-such-section]\n")
            out = os.path.join(d, "readings.jsonl")
            with open(out, "wb") as f:
                proc = self.run_with_fd_closed(2, ["serve", "-c", cfg], stdout=f)
            with open(out, "rb") as f:
                written = f.read()
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(written, b"")

    def test_help_on_a_closed_stdout_exits_0(self):
        proc = self.run_cli(["serve", "--help"], stdout=self.closed_pipe(), stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
        self.assertNotIn(b"Exception ignored", proc.stderr)

    def test_a_usage_error_on_a_closed_stderr_exits_2(self):
        proc = self.run_cli(["doctor", "--no-such-option"], stdout=subprocess.DEVNULL, stderr=self.closed_pipe())
        self.assertEqual(proc.returncode, 2)

    def test_serve_interrupted_with_a_closed_stderr_exits_0(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[receiver]\nlisten = "127.0.0.1"\nport = {port}\nallow_from = ["127.0.0.1"]\n')
            proc = subprocess.Popen([sys.executable, "-m", "dearstick", "serve", "-c", cfg], stdout=subprocess.DEVNULL,
                                    stderr=self.closed_pipe(), env=dict(os.environ, PYTHONPATH=SRC))
            try:
                asyncio.run(self.connect_once(port))  # the logging for that connection fails too
                proc.send_signal(signal.SIGINT)
                proc.wait(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        self.assertEqual(proc.returncode, 0)

    @unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full")
    def test_a_full_disk_output_file_exits_1(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[receiver]\nlisten = "127.0.0.1"\nport = {port}\nallow_from = ["127.0.0.1"]\n'
                        '[history]\nenabled = false\n[output]\npath = "/dev/full"\n')
            proc = subprocess.Popen([sys.executable, "-m", "dearstick", "serve", "-c", cfg], stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, env=dict(os.environ, PYTHONPATH=SRC))
            try:
                asyncio.run(self.dongle(port))
                _, err = proc.communicate(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        self.assertEqual(proc.returncode, 1, err.decode(errors="replace"))
        self.assertIn(b"cannot write output", err)
        self.assertNotIn(b"Exception ignored", err)

    def test_serve_stopped_with_sigterm_cleans_up_and_exits_0(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "dearstick.toml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(f'[receiver]\nlisten = "127.0.0.1"\nport = {port}\nallow_from = ["127.0.0.1"]\n'
                        '[history]\nenabled = false\n')
            proc = subprocess.Popen([sys.executable, "-m", "dearstick", "serve", "-c", cfg], stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, env=dict(os.environ, PYTHONPATH=SRC))
            try:
                closed_by_receiver = asyncio.run(self.stopped_while_connected(port, proc))
                _, err = proc.communicate(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        self.assertEqual(proc.returncode, 0, err.decode(errors="replace"))
        self.assertTrue(closed_by_receiver, "the receiver did not close the dongle's connection on SIGTERM")

    async def stopped_while_connected(self, port: int, proc: subprocess.Popen) -> bool:
        for _ in range(50):  # until the receiver is listening
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                break
            except OSError:
                await asyncio.sleep(0.1)
        await asyncio.sleep(0.5)  # the session is up, settling
        proc.send_signal(signal.SIGTERM)
        try:
            await asyncio.wait_for(reader.read(), 5)  # EOF once the receiver closes its own side
            return True
        except (asyncio.TimeoutError, OSError):
            return False
        finally:
            writer.close()

    async def connect_once(self, port: int) -> None:
        for _ in range(50):  # until the receiver is listening
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
                break
            except OSError:
                await asyncio.sleep(0.1)
        await asyncio.sleep(0.5)
        writer.close()
        await asyncio.sleep(0.2)

    async def dongle(self, port: int) -> None:
        for _ in range(50):  # until the receiver is listening
            sim = SimDongle()
            task = asyncio.create_task(sim.run("127.0.0.1", port))
            await asyncio.sleep(0.1)
            if sim.connected.is_set():
                break
            await task
        await asyncio.wait({task}, timeout=5)  # the receiver settles, reads a single time, fails to write, stops
        sim.disconnect()
        await asyncio.wait_for(task, 2)


if __name__ == "__main__":
    unittest.main()
