"""Settings read from the environment, and the fixed Librus endpoint constants.

Nothing here reads the environment, the network or the logging configuration at import time:
`Settings.from_env()` and `configure_logging()` are called by whoever starts the app.
"""

import logging
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import NoReturn
from zoneinfo import ZoneInfo

from school_ical_pl.i18n import LANGUAGES, PL

log = logging.getLogger(__name__)

DEFAULT_CACHE_TTL_SECONDS = 1800
MIN_CACHE_TTL_SECONDS = 1800  # conservative polling: enforced (PRD)
DEFAULT_WEEKS_AHEAD = 4
DEFAULT_TIMEZONE = "Europe/Warsaw"
# Domain part of event UIDs and PRODID. Changing it later makes calendar apps
# treat every event as new, so keep it stable once feeds are subscribed.
DEFAULT_UID_DOMAIN = "school-ical-pl.invalid"
MIN_TOKEN_LENGTH = 32  # ACCESS_TOKEN: the secret behind every link (security M1)
SHARED, PER_FEED = "shared", "per-feed"  # FEED_TOKENS_MODE
V1, V2 = "v1", "v2"  # UID_SCHEME
_REVISION = re.compile(r"([0-9a-f]{32}/(?:calendar|events|homework))=([1-9][0-9]{0,8})")
# PUBLIC_URL: scheme, host, optional port and path. No user, query or fragment.
_PUBLIC_URL = re.compile(
    r"https?://(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+)(:[0-9]{1,5})?(/[A-Za-z0-9._~%/-]*)?"
)

# --- Librus portal constants (from szkolny-eu reverse engineering) ---
PORTAL_AUTHORIZE = "https://portal.librus.pl/konto-librus/redirect/dru"
PORTAL_LOGIN = "https://portal.librus.pl/konto-librus/login/action"
PORTAL_TOKEN_URL = "https://portal.librus.pl/oauth2/access_token"
PORTAL_API = "https://portal.librus.pl/api"
API_BASE = "https://api.librus.pl/2.0"
CLIENT_ID = "VaItV6oRutdo8fnjJwysnTjVlvaswf52ZqmXsJGP"
REDIRECT_URI = "app://librus"
UA = "Mozilla/5.0 (Linux; Android 12; Build/RQ3A) LibrusMobileApp"


def _default_tz() -> ZoneInfo:
    return ZoneInfo(DEFAULT_TIMEZONE)


def auth_required(env: Mapping[str, str]) -> bool:
    return env.get("REQUIRE_AUTH", "true").lower() in ("1", "true", "yes")


def _parse_revisions(value: str) -> dict[str, int]:
    """`<feed_id>/<kind>=<n>,...`. The error never repeats the value: it may be a pasted secret."""
    revisions: dict[str, int] = {}
    entries = [e.strip() for e in value.split(",") if e.strip()]
    for number, entry in enumerate(entries, start=1):
        match = _REVISION.fullmatch(entry)
        if match is None or match[1] in revisions:
            raise ValueError(
                f"FEED_TOKEN_REVISIONS: entry {number} is not a new "
                "<feed_id>/<calendar|events|homework>=<n>"
            )
        revisions[match[1]] = int(match[2])
    return revisions


@dataclass(frozen=True)
class Settings:
    """Application settings. `from_env` keeps the variable names and defaults the app always had."""

    librus_email: str
    librus_pass: str = field(repr=False)
    cache_ttl: int = DEFAULT_CACHE_TTL_SECONDS
    weeks_ahead: int = DEFAULT_WEEKS_AHEAD
    tz: ZoneInfo = field(default_factory=_default_tz)
    access_token: str = field(default="", repr=False)
    require_auth: bool = True
    uid_domain: str = DEFAULT_UID_DOMAIN
    uid_scheme: str = V2
    feed_tokens_mode: str = PER_FEED
    # "<feed_id>/<kind>" -> how often that feed's link has been revoked
    token_revisions: Mapping[str, int] = field(default_factory=dict)
    feed_lang: str = PL  # the labels of a feed asked for without `lang=`
    public_url: str = ""  # where feed links point; "": where the page was opened

    def __post_init__(self) -> None:
        if self.cache_ttl < MIN_CACHE_TTL_SECONDS:
            log.warning(
                f"CACHE_TTL_SECONDS={self.cache_ttl} is below the 30 min minimum; "
                f"using {MIN_CACHE_TTL_SECONDS}"
            )
            object.__setattr__(self, "cache_ttl", MIN_CACHE_TTL_SECONDS)

    @property
    def account(self) -> str:
        """The parent's Librus account as feed ids and v2 UIDs know it."""
        return self.librus_email.strip().lower()

    def problem(self) -> str | None:
        """Why the app must not start with these settings, or None."""
        if self.require_auth and not self.access_token:
            return "ACCESS_TOKEN (access_token) is not set but REQUIRE_AUTH is true"
        if self.access_token and len(self.access_token) < MIN_TOKEN_LENGTH:
            return f"ACCESS_TOKEN (access_token) needs at least {MIN_TOKEN_LENGTH} characters"
        if self.uid_scheme not in (V1, V2):
            return f"UID_SCHEME must be {V1} or {V2}"
        if self.feed_tokens_mode not in (SHARED, PER_FEED):
            return f"FEED_TOKENS_MODE must be {SHARED} or {PER_FEED}"
        if self.feed_lang not in LANGUAGES:
            return f"FEED_LANG must be {' or '.join(LANGUAGES)}"
        if self.public_url and not _PUBLIC_URL.fullmatch(self.public_url):
            return "PUBLIC_URL must be http(s)://host[:port][/path] and nothing else"
        if self.token_revisions and not self.access_token:
            return "FEED_TOKEN_REVISIONS needs ACCESS_TOKEN"
        if self.token_revisions and self.feed_tokens_mode != PER_FEED:
            return "FEED_TOKEN_REVISIONS needs FEED_TOKENS_MODE=per-feed"
        return None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        """Read the settings. Missing LIBRUS_EMAIL or LIBRUS_PASS raise KeyError.

        Exits with status 1 when the access-token settings cannot work (see `problem`).
        """
        env = os.environ if environ is None else environ
        try:
            revisions = _parse_revisions(env.get("FEED_TOKEN_REVISIONS", ""))
        except ValueError as e:
            _refuse(str(e))
        settings = cls(
            librus_email=env["LIBRUS_EMAIL"],
            librus_pass=env["LIBRUS_PASS"],
            cache_ttl=int(env.get("CACHE_TTL_SECONDS", str(DEFAULT_CACHE_TTL_SECONDS))),
            weeks_ahead=int(env.get("WEEKS_AHEAD", str(DEFAULT_WEEKS_AHEAD))),
            tz=ZoneInfo(env.get("TIMEZONE", DEFAULT_TIMEZONE)),
            access_token=env.get("ACCESS_TOKEN", ""),
            require_auth=auth_required(env),
            uid_domain=env.get("UID_DOMAIN", DEFAULT_UID_DOMAIN),
            uid_scheme=env.get("UID_SCHEME", V2),
            feed_tokens_mode=env.get("FEED_TOKENS_MODE", PER_FEED),
            token_revisions=revisions,
            feed_lang=env.get("FEED_LANG", PL),
            public_url=env.get("PUBLIC_URL", "").strip().rstrip("/"),
        )
        problem = settings.problem()
        if problem:
            _refuse(problem)
        return settings


def _refuse(problem: str) -> NoReturn:
    log.critical(problem)
    sys.exit(1)


def configure_logging() -> None:
    """The log format the app has always used. Called by the entry points, never on import."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    # The dev server logs every request line at INFO, query string and token included.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
