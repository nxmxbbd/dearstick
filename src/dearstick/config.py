"""Configuration: a TOML file, plus environment variables for the credentials.

The password comes from `password_file` or the DEARSTICK_PASSWORD
environment variable, never from the TOML file itself or the command line.
With both set, the environment variable wins. A set DEARSTICK_USER overrides
`[login] user`; an empty variable counts as unset.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from dataclasses import dataclass, field


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    listen: str = "0.0.0.0"
    port: int = 27250
    allow_from: frozenset[str] = frozenset()
    unit: int = 2
    poll_seconds: float = 30.0
    request_timeout: float = 10.0
    settle_seconds: float = 2.0
    user: bytes | None = None
    password: bytes | None = field(default=None, repr=False)
    history: bool = True
    history_minutes: float = 60.0
    login_retry_seconds: float = 900.0
    login_retry_max_seconds: float = 14400.0
    output: str = "-"

    @property
    def can_log_in(self) -> bool:
        return bool(self.user) and bool(self.password)


_SECTIONS = {
    "receiver": {"listen", "port", "allow_from", "unit", "poll_seconds", "request_timeout"},
    "login": {"user", "password_file"},
    "history": {"enabled", "interval_minutes"},
    "output": {"path"},
}


def load(path: str | None, env: dict | None = None) -> Settings:
    env = os.environ if env is None else env
    raw: dict = {}
    if path:
        try:
            with open(path, "rb") as f:
                raw = tomllib.load(f)
        except UnicodeDecodeError:  # its message would quote one of the file's bytes
            raise ConfigError(f"cannot read {path}: it is not UTF-8 text") from None
        except tomllib.TOMLDecodeError as exc:  # its message can quote a file character: keep only where
            where = re.search(r" \(at [^()]*\)$", str(exc))
            raise ConfigError(f"cannot read {path}: not valid TOML{where[0] if where else ''}") from None
        except ValueError:  # not wrapped by tomllib --- an integer past the int conversion limit, for one
            raise ConfigError(f"cannot read {path}: a value cannot be converted") from None
        except (OSError, RecursionError) as exc:  # RecursionError: nesting too deep
            raise ConfigError(f"cannot read {path}: {exc}") from None
    return from_dict(raw, env)


def from_dict(raw: dict, env: dict) -> Settings:
    for section, values in raw.items():
        if section not in _SECTIONS or not isinstance(values, dict):
            raise ConfigError(f"unrecognized section [{section}]")
        if section == "login" and "password" in values:
            raise ConfigError("the password belongs in password_file or DEARSTICK_PASSWORD, not in the config file")
        unknown = set(values) - _SECTIONS[section]
        if unknown:
            raise ConfigError(f"unrecognized key(s) in [{section}]: {', '.join(sorted(unknown))}")

    rc = raw.get("receiver", {})
    lg = raw.get("login", {})
    hi = raw.get("history", {})
    out = raw.get("output", {})

    allow = rc.get("allow_from", [])
    if not isinstance(allow, list):
        raise ConfigError("allow_from needs to be a list of addresses")
    allow_from = set()
    for addr in allow:
        if not isinstance(addr, str):
            raise ConfigError(f"allow_from: entries must be address strings, not {type(addr).__name__}")  # no repr of any value
        try:
            ip = ipaddress.ip_address(addr)
        except (TypeError, ValueError):
            raise ConfigError(f"allow_from: {addr!r} does not name an IP address") from None
        if isinstance(ip, ipaddress.IPv6Address) and ip.scope_id is not None:
            raise ConfigError(f"allow_from: {addr!r} carries a scope (%...); scoped addresses are not supported")
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped  # peers get the same reduction (receiver.peer_address)
        allow_from.add(str(ip))

    toml_user = _str(lg, "user", None)  # checked even with DEARSTICK_USER overriding it
    # The variables hold their own bytes: no encoding error, nothing to print. An empty one counts as unset.
    env_user, env_password = env.get("DEARSTICK_USER"), env.get("DEARSTICK_PASSWORD")
    user = os.fsencode(env_user) if env_user else toml_user.encode() if toml_user else None
    password = os.fsencode(env_password) if env_password else None
    password_file = _path(lg, "password_file", None)
    if password is None and password_file:
        try:
            with open(password_file, "rb") as f:
                password = f.read().rstrip(b"\r\n")
        except OSError as exc:
            raise ConfigError(f"cannot read the password_file: {exc}") from None
        if not password:
            raise ConfigError("password_file gave an empty password")

    listen = _str(rc, "listen", "0.0.0.0")
    try:
        listen_ip = ipaddress.ip_address(listen)
    except ValueError:
        raise ConfigError(f"listen: {listen!r} does not name an IP address") from None
    if isinstance(listen_ip, ipaddress.IPv6Address) and listen_ip.scope_id is not None:
        raise ConfigError(f"listen: {listen!r} carries a scope (%...); scoped addresses are not supported")

    settings = Settings(
        listen=listen,
        port=_int(rc, "port", 27250, 1, 65535),
        allow_from=frozenset(allow_from),
        unit=_int(rc, "unit", 2, 1, 247),
        poll_seconds=_num(rc, "poll_seconds", 30, 5, 3600),
        request_timeout=_num(rc, "request_timeout", 10, 1, 120),
        user=user,
        password=password,
        history=_bool(hi, "enabled", True),
        history_minutes=_num(hi, "interval_minutes", 60, 5, 180),
        output=_path(out, "path", "-"),
    )
    for name in (settings.user, toml_user.encode() if toml_user else None):  # the TOML one even when it is overridden
        if name is not None and not 1 <= len(name) <= 32:
            raise ConfigError("the user name must be 1-32 bytes")
    return settings


def _int(d: dict, key: str, default: int, lo: int, hi: int) -> int:
    value = d.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise ConfigError(f"{key} must be an integer in the range {lo} to {hi}")
    return value


def _str(d: dict, key: str, default: str | None) -> str | None:
    if key not in d:
        return default
    if not isinstance(d[key], str) or not d[key]:
        raise ConfigError(f"{key} must be a string that is not empty")
    if "\x00" in d[key]:  # no path, address or name can contain one
        raise ConfigError(f"{key} holds a NUL character")
    return d[key]


def _path(d: dict, key: str, default: str | None) -> str | None:
    value = _str(d, key, default)
    if value is not None:
        try:
            os.fsencode(value)
        except UnicodeError:  # open() would raise it rather than OSError, under a non-UTF-8 locale say
            raise ConfigError(f"{key} cannot be encoded into this system's file names") from None
    return value


def _bool(d: dict, key: str, default: bool) -> bool:
    if key not in d:
        return default
    if not isinstance(d[key], bool):
        raise ConfigError(f"{key} must be set to true or false")
    return d[key]


def _num(d: dict, key: str, default: float, lo: float, hi: float) -> float:
    value = d.get(key, default)
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not lo <= value <= hi:
        raise ConfigError(f"{key} must be a number in the range {lo} to {hi}")
    return float(value)
