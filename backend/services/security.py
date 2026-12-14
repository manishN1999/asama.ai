"""API-key hashing and webhook payload signing (carried forward from v1).

Agent API keys are high-entropy random tokens, so a plain SHA-256 (with a
per-agent random salt stored in the hash string) is the right primitive here -
we need lookup by prefix plus a constant-time compare, not password hardening.
bcrypt/argon2 on every request would burn CPU for no security gain against a
160-bit random token.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

API_KEY_PREFIX = "an_live_"
_KEY_BYTES = 32


def generate_api_key() -> str:
    return API_KEY_PREFIX + secrets.token_urlsafe(_KEY_BYTES)


def key_prefix(api_key: str) -> str:
    """Short, non-secret prefix used to look the agent up without a table scan."""
    return api_key[: len(API_KEY_PREFIX) + 8]


def hash_api_key(api_key: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(8)
    digest = hashlib.sha256(f"{salt}:{api_key}".encode("utf-8")).hexdigest()
    return f"{salt}${digest}"


def verify_api_key(api_key: str, stored: str) -> bool:
    try:
        salt, expected = stored.split("$", 1)
    except ValueError:
        return False
    actual = hashlib.sha256(f"{salt}:{api_key}".encode("utf-8")).hexdigest()
    return hmac.compare_digest(actual, expected)


def generate_webhook_secret() -> str:
    return secrets.token_hex(24)


def sign_payload(secret: str, body: bytes) -> str:
    """HMAC-SHA256 over the raw request body, hex encoded.

    Receivers must verify over the *raw* bytes, not re-serialised JSON.
    """
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: bytes, signature: str) -> bool:
    return hmac.compare_digest(sign_payload(secret, body), signature or "")
