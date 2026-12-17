"""Opaque feed ids and link tokens (security M1, AC3.1).

Both are HMACs keyed with ACCESS_TOKEN, so nothing is stored and they survive restarts:

- feed id = HMAC(secret, account|child): names a child in URLs and logs without the login.
- per-feed link token = HMAC(secret, feed id, kind, revision): opens that one feed. Raising the
  feed's revision (FEED_TOKEN_REVISIONS) revokes its old link and no other.

The subscribe page's sign-in cookie is signed with the same key: when it ends and an HMAC of that.

Changing ACCESS_TOKEN changes every id and token, and ends every sign-in.
"""

import base64
import hashlib
import hmac
import re
from urllib.parse import urlencode

from school_ical_pl.config import PER_FEED, Settings

FEED_ID_LENGTH = 32  # hex characters: 128 bits
_SESSION = re.compile(r"([0-9]{1,12})\.[0-9a-f]{64}")


def _digest(settings: Settings, message: str) -> bytes:
    key = settings.access_token.encode()
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def feed_id(settings: Settings, login: str) -> str:
    return _digest(settings, f"{settings.account}|{login}").hex()[:FEED_ID_LENGTH]


def feed_token(settings: Settings, fid: str, kind: str) -> str:
    """The token that opens one feed: the shared ACCESS_TOKEN, or the feed's own."""
    if settings.feed_tokens_mode != PER_FEED or not settings.access_token:
        return settings.access_token  # shared, or "" when auth is off
    revision = settings.token_revisions.get(f"{fid}/{kind}", 0)
    digest = _digest(settings, f"link-token|{fid}|{kind}|{revision}")
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def feed_path(settings: Settings, fid: str, kind: str) -> str:
    """A feed's address below the app's root, with the token that opens it."""
    token = feed_token(settings, fid, kind)
    query = f"?{urlencode({'token': token})}" if token else ""
    return f"/feeds/{fid}/{kind}.ics{query}"


def token_matches(given: str, expected: str) -> bool:
    """Constant-time comparison. On bytes: `compare_digest` rejects non-ASCII text (L1)."""
    return hmac.compare_digest(
        given.encode("utf-8", "surrogatepass"), expected.encode("utf-8")
    )


def session_value(settings: Settings, expires: int) -> str:
    """The sign-in cookie that ends at `expires` (Unix time). It does not hold the token."""
    return f"{expires}.{_digest(settings, f'subscribe-session|{expires}').hex()}"


def session_is_valid(settings: Settings, value: str, now: float) -> bool:
    match = _SESSION.fullmatch(value)
    if match is None:
        return False
    expires = int(match[1])
    return token_matches(value, session_value(settings, expires)) and now < expires


def child_ref(settings: Settings, login: str) -> str:
    """How a child is named in logs at INFO and above (security L2)."""
    return f"child {feed_id(settings, login)[:8]}"
