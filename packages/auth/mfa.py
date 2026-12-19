"""Second login factor: time-based one-time passwords (RFC 6238) and recovery codes."""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import List, Optional
from urllib.parse import quote, urlencode

from packages.database.models import User

PERIOD = 30
DIGITS = 6
RECOVERY_CODES = 10


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def provisioning_uri(secret: str, email: str, issuer: str) -> str:
    """Address that authenticator apps read from a QR code."""
    query = urlencode({"secret": secret, "issuer": issuer, "digits": DIGITS, "period": PERIOD})
    return f"otpauth://totp/{quote(issuer)}:{quote(email)}?{query}"


def code_at(secret: str, counter: int) -> str:
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def _matching_counter(secret: str, code: str, after: Optional[int]) -> Optional[int]:
    """Counter of a valid code. One period of clock difference is allowed, a used code is not."""
    now = int(time.time()) // PERIOD
    for counter in (now, now - 1, now + 1):
        if hmac.compare_digest(code_at(secret, counter), code) and (after is None or counter > after):
            return counter
    return None


def _hash(code: str) -> str:
    # The codes are random and long enough that a plain hash cannot be reversed by guessing
    return hashlib.sha256(code.replace("-", "").lower().encode()).hexdigest()


def new_recovery_codes(user: User) -> List[str]:
    """Replace the recovery codes. Only their hashes are stored, so they can be shown once."""
    codes = [f"{raw[:8]}-{raw[8:]}" for raw in (secrets.token_hex(8) for _ in range(RECOVERY_CODES))]
    user.mfa_recovery_codes = [_hash(code) for code in codes]
    return codes


def verify(user: User, code: str) -> bool:
    """Check a one-time password or recovery code and use it up. The caller commits."""
    code = "".join(code.split())
    if not user.mfa_secret or not code:
        return False
    if code.isascii() and code.isdigit() and len(code) == DIGITS:
        counter = _matching_counter(user.mfa_secret, code, user.mfa_last_counter)
        if counter is None:
            return False
        user.mfa_last_counter = counter
        return True
    hashed = _hash(code)
    remaining = list(user.mfa_recovery_codes or [])
    if hashed not in remaining:
        return False
    remaining.remove(hashed)
    user.mfa_recovery_codes = remaining
    return True


def switch_off(user: User) -> None:
    user.mfa_enabled = False
    user.mfa_method = None
    user.mfa_secret = None
    user.mfa_recovery_codes = None
    user.mfa_last_counter = None
