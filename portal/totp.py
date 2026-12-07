"""
Time-based one-time passwords (RFC 6238) and recovery codes for the second factor at sign-in
(Documentation/adr/0072-second-factor.md). Only the algorithm: storing, sealing and the rules of use are in
secondfactor.py.

A secret is 20 random bytes (RFC 4226 §4), written in base32 without padding for the authenticator app. A code is
HMAC-SHA1 of the 30-second step counter, truncated to 6 digits; check() accepts the step before, the current one and
the one after (a phone's clock may be 30 seconds off) and returns the step it matched, so that the caller can refuse
that step and every earlier one next time.

Recovery codes are 10 base32 characters (50 bits), shown as two groups of five; the store keeps an HMAC-SHA256 digest
of each, keyed per account (digest()).
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

STEP = 30                # seconds per code
DIGITS = 6
WINDOW = 1               # steps accepted on each side of the current one
SECRET_BYTES = 20
RECOVERY_COUNT = 10
RECOVERY_LENGTH = 10
ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"     # base32 (RFC 4648): no 0, 1, 8 or 9 to mistake for letters


def new_secret() -> str:
    """A new secret, base32 without padding (32 characters)."""
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii").rstrip("=")


def _key(secret: str) -> bytes:
    text = secret.strip().replace(" ", "").upper()
    return base64.b32decode(text + "=" * (-len(text) % 8))


def code_at(secret: str, step: int) -> str:
    """The code of a step (RFC 4226's HOTP with the step as the counter)."""
    mac = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** DIGITS).zfill(DIGITS)


def step_now(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP)


def clean_code(value) -> str | None:
    """A typed code as six digits (spaces removed), or None when it is not one."""
    text = "".join(str(value or "").split())
    return text if len(text) == DIGITS and text.isascii() and text.isdigit() else None


def check(secret: str, value, after: int = -1, now: float | None = None) -> int | None:
    """The step whose code was typed, within the window around now and later than `after` (the last step accepted),
    or None. Every candidate is compared in constant time."""
    code = clean_code(value)
    if code is None:
        return None
    current, found = step_now(now), None
    for step in range(current - WINDOW, current + WINDOW + 1):
        if hmac.compare_digest(code_at(secret, step), code) and step > after and found is None:
            found = step
    return found


def uri(secret: str, account: str, issuer: str) -> str:
    """The otpauth:// address the QR code carries (Google Authenticator's key URI format, read by every common app)."""
    label = quote(f"{issuer}:{account}", safe="")
    return f"otpauth://totp/{label}?" + urlencode({"secret": secret, "issuer": issuer, "algorithm": "SHA1",
                                                     "digits": DIGITS, "period": STEP}, quote_via=quote)


def grouped(secret: str) -> str:
    """The secret in groups of four, as the page shows it for typing."""
    return " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))


def new_recovery_codes() -> list[str]:
    """Ten new recovery codes, as shown: "ABCDE-FGH23"."""
    codes = []
    for _ in range(RECOVERY_COUNT):
        text = "".join(secrets.choice(ALPHABET) for _ in range(RECOVERY_LENGTH))
        codes.append(text[:5] + "-" + text[5:])
    return codes


def clean_recovery(value) -> str | None:
    """A typed recovery code without spaces or hyphens, upper case, or None when it cannot be one."""
    text = "".join(c for c in str(value or "").upper() if c not in " -\t")
    return text if len(text) == RECOVERY_LENGTH and all(c in ALPHABET for c in text) else None


def digest(code: str, key: str) -> str:
    """What the store keeps of a recovery code: HMAC-SHA256 of its clean form, keyed per account."""
    return hmac.new(key.encode(), (clean_recovery(code) or "").encode(), hashlib.sha256).hexdigest()
