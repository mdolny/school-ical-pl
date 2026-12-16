"""Opaque feed ids and link tokens (security M1, AC3.1).

Both are HMACs keyed with ACCESS_TOKEN, so nothing is stored and they survive restarts:

- feed id = HMAC(secret, account|child): names a child in URLs and logs without the login.
- per-feed link token = HMAC(secret, feed id, kind, revision): opens that one feed. Raising the
  feed's revision (FEED_TOKEN_REVISIONS) revokes its old link and no other.

Changing ACCESS_TOKEN changes every id and token.
"""

import base64
import hashlib
import hmac

from school_ical_pl.config import PER_FEED, Settings

FEED_ID_LENGTH = 32  # hex characters: 128 bits


def _digest(settings: Settings, message: str) -> bytes:
    key = settings.access_token.encode()
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def feed_id(settings: Settings, login: str) -> str:
    account = settings.librus_email.strip().lower()
    return _digest(settings, f"{account}|{login}").hex()[:FEED_ID_LENGTH]


def feed_token(settings: Settings, fid: str, kind: str) -> str:
    """The token that opens one feed: the shared ACCESS_TOKEN, or the feed's own."""
    if settings.feed_tokens_mode != PER_FEED or not settings.access_token:
        return settings.access_token  # shared, or "" when auth is off
    revision = settings.token_revisions.get(f"{fid}/{kind}", 0)
    digest = _digest(settings, f"link-token|{fid}|{kind}|{revision}")
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def token_matches(given: str, expected: str) -> bool:
    """Constant-time comparison. On bytes: `compare_digest` rejects non-ASCII text (L1)."""
    return hmac.compare_digest(
        given.encode("utf-8", "surrogatepass"), expected.encode("utf-8")
    )


def child_ref(settings: Settings, login: str) -> str:
    """How a child is named in logs at INFO and above (security L2)."""
    return f"child {feed_id(settings, login)[:8]}"
