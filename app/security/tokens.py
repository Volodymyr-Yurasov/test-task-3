import hashlib
import re
import secrets

TOKEN_PREFIX = "dk_"
# token_urlsafe(32) is always 43 chars of [A-Za-z0-9_-]
TOKEN_RE = re.compile(r"dk_[A-Za-z0-9_-]{43}")


def generate_token() -> str:
    """New plaintext API token. Shown to the user once; only its hash is stored."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(plaintext: str) -> str:
    """sha256 lower-case hex (matches the DB CHECK `^[0-9a-f]{64}$`)."""
    return hashlib.sha256(plaintext.encode()).hexdigest()
