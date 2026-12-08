"""Small pure-python helpers: sizes, share tokens, passwords, expiry.

Kept free of any Telegram imports so the logic can be unit-tested offline.
"""
import hashlib
import secrets
import time

# ---------------------------------------------------------------- sizes

_UNITS = ["B", "KB", "MB", "GB", "TB"]


def format_size(num_bytes) -> str:
    """1234567 -> '1.18 MB'. None/0 -> '0 B'."""
    n = float(num_bytes or 0)
    for unit in _UNITS:
        if n < 1024 or unit == _UNITS[-1]:
            return f"{n:.2f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.2f} TB"


# ---------------------------------------------------------------- tokens

def new_token(nbytes: int = 12) -> str:
    """Unguessable share token, e.g. 'xK9..._-' (safe inside a t.me link)."""
    return secrets.token_urlsafe(nbytes)


# ---------------------------------------------------------------- passwords

def hash_password(password: str, salt_hex: str = None):
    """Return (hash_hex, salt_hex). Uses PBKDF2-HMAC-SHA256."""
    if salt_hex is None:
        salt_hex = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 100_000
    )
    return digest.hex(), salt_hex


def verify_password(password: str, hash_hex: str, salt_hex: str) -> bool:
    candidate, _ = hash_password(password, salt_hex)
    return secrets.compare_digest(candidate, hash_hex)


# ---------------------------------------------------------------- expiry

# expiry key -> seconds from now (None = never expires)
EXPIRY_OPTIONS = {
    "never": None,
    "24h": 24 * 60 * 60,
    "7d": 7 * 24 * 60 * 60,
}


def expiry_timestamp(option: str, now: float = None):
    """Convert an expiry option key to an absolute unix timestamp (or None)."""
    seconds = EXPIRY_OPTIONS.get(option, None)
    if seconds is None:
        return None
    return (now if now is not None else time.time()) + seconds


def is_expired(expires_at, now: float = None) -> bool:
    if expires_at is None:
        return False
    return (now if now is not None else time.time()) >= float(expires_at)
