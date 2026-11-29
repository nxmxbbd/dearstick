"""The challenge and the login (docs/04 4.2-4.3)."""

from __future__ import annotations

import hashlib
import hmac

from . import requests


class AuthError(Exception):
    """A challenge or login reply whose shape is not the documented one."""


def login_mac(password: bytes, challenge: bytes) -> bytes:
    """HMAC-SHA256 over the challenge, keyed with the password's SHA-256."""
    return hmac.new(hashlib.sha256(password).digest(), challenge, hashlib.sha256).digest()


def parse_challenge(payload: bytes) -> bytes:
    """[unit][41][24][len][challenge:16][01?]; parsing goes by len (docs/04 4.2)."""
    _check_head(payload, requests.SUB_CHALLENGE)
    length = payload[3]
    if length < 16 or len(payload) < 4 + length:
        raise AuthError(f"challenge reply is too short (len {length})")
    return payload[4:20]


def parse_login_status(payload: bytes) -> int:
    """[unit][41][25][len][status]...; the bytes past status stay undecoded (docs/04 4.3)."""
    _check_head(payload, requests.SUB_LOGIN)
    length = payload[3]
    if length < 1 or len(payload) < 4 + length:
        raise AuthError(f"login reply is too short (len {length})")
    return payload[4]


def _check_head(payload: bytes, sub: int) -> None:
    if len(payload) < 4 or payload[1] != requests.FC_MGMT or payload[2] != sub:
        raise AuthError(f"reply of an unexpected shape: {payload[:4].hex(' ')}")
