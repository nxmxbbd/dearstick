"""The command line: `dearstick serve` and `dearstick doctor`."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import math
import signal
import sys

from . import __version__, config
from .doctor import Doctor, ListenError
from .receiver import EMPTY_ALLOW_FROM, OutputError, Receiver, jsonl_writer


def _report(message: str) -> None:
    """A single line on stderr; a broken stderr is handled once main() returns."""
    if sys.stderr is None:  # fd 2 closed at start: print() would fall to stdout, the JSON lines
        return
    with contextlib.suppress(OSError, ValueError):
        print(f"dearstick: {message}", file=sys.stderr)


def _close_quietly(stream) -> None:
    with contextlib.suppress(OSError, ValueError):
        stream.close()


def main(argv: list[str] | None = None) -> int:
    """Runs one command; the exit status survives broken output streams."""
    try:
        code = _run(argv)
    except SystemExit as exc:  # argparse: --help, --version, a usage error
        code = exc.code if isinstance(exc.code, int) else 0 if exc.code is None else 2
    for stream in (sys.stdout, sys.stderr):
        if stream is None:  # fd 1 or 2 had been closed at start
            continue
        try:
            stream.flush()
        except (OSError, ValueError):
            _close_quietly(stream)  # otherwise Python's exit-time flush fails again and the status becomes 120
    return code


async def _serve(receiver: Receiver) -> None:
    """serve_forever(); SIGTERM, a service manager's stop, ends it as Ctrl-C does."""
    task = asyncio.current_task()
    with contextlib.suppress(NotImplementedError, RuntimeError):  # no signal handlers on this platform, or in this thread
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    with contextlib.suppress(asyncio.CancelledError):
        await receiver.serve_forever()


def _seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f"{text!r} is not a valid number of seconds")
    return value


def _run(argv: list[str] | None) -> int:
    parser = argparse.ArgumentParser(prog="dearstick", description="A read-only receiver for the SDongle northbound interface.")
    parser.add_argument("--version", action="version", version=f"dearstick {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the receiver, writing JSON lines")
    serve.add_argument("-c", "--config", required=True, help="TOML file holding the configuration")
    serve.add_argument("-v", "--verbose", action="store_true", help="turn on debug logging")
    doctor = sub.add_parser("doctor", help="walk through the setup one step at a time")
    doctor.add_argument("-c", "--config", help="TOML file holding the configuration")
    doctor.add_argument("--wait", type=_seconds, default=600.0, help="seconds to wait for a connection (default 600)")
    args = parser.parse_args(argv)

    logging.basicConfig(
        stream=sys.stderr,
        level=logging.DEBUG if getattr(args, "verbose", False) else logging.INFO,
        format="%(asctime)s %(message)s",
    )
    try:
        settings = config.load(args.config)
    except config.ConfigError as exc:
        _report(str(exc))
        return 2

    if args.command == "doctor":
        if sys.stdout is None:  # the report matters here: no silent run, no unseen login
            _report("cannot open standard output: the descriptor is closed")
            return 1
        try:
            return asyncio.run(Doctor(settings, wait=args.wait).run())
        except (OutputError, ListenError) as exc:
            _report(str(exc))
            return 1
        except KeyboardInterrupt:
            return 130

    if not settings.allow_from:
        _report(EMPTY_ALLOW_FROM)
        return 2
    if settings.output == "-" and sys.stdout is None:
        _report("cannot open standard output: the descriptor is closed")
        return 1
    try:
        stream = sys.stdout if settings.output == "-" else open(settings.output, "a", encoding="utf-8")
    except OSError as exc:
        _report(f"cannot open {settings.output}: {exc}")
        return 1
    receiver = Receiver(settings, jsonl_writer(stream))
    try:
        asyncio.run(_serve(receiver))
    except OutputError as exc:
        _report(str(exc))
        return 1
    except OSError as exc:  # the only OSError raised here is Receiver.start() binding the port
        _report(f"cannot listen at {settings.listen}:{settings.port}: {exc}")
        return 1
    except KeyboardInterrupt:
        return 0
    return 0
