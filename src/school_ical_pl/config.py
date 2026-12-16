"""Settings read from the environment, and the fixed Librus endpoint constants.

Nothing here reads the environment, the network or the logging configuration at import time:
`Settings.from_env()` and `configure_logging()` are called by whoever starts the app.
"""

import logging
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

DEFAULT_CACHE_TTL_SECONDS = 1800
MIN_CACHE_TTL_SECONDS = 1800  # conservative polling: enforced (PRD)
DEFAULT_WEEKS_AHEAD = 4
DEFAULT_TIMEZONE = "Europe/Warsaw"
# Domain part of event UIDs and PRODID. Changing it later makes calendar apps
# treat every event as new, so keep it stable once feeds are subscribed.
DEFAULT_UID_DOMAIN = "school-ical-pl.invalid"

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

    def __post_init__(self) -> None:
        if self.cache_ttl < MIN_CACHE_TTL_SECONDS:
            log.warning(
                f"CACHE_TTL_SECONDS={self.cache_ttl} is below the 30 min minimum; "
                f"using {MIN_CACHE_TTL_SECONDS}"
            )
            object.__setattr__(self, "cache_ttl", MIN_CACHE_TTL_SECONDS)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        """Read the settings. Missing LIBRUS_EMAIL or LIBRUS_PASS raise KeyError.

        Exits with status 1 when REQUIRE_AUTH is on but ACCESS_TOKEN is empty, as before.
        """
        env = os.environ if environ is None else environ
        settings = cls(
            librus_email=env["LIBRUS_EMAIL"],
            librus_pass=env["LIBRUS_PASS"],
            cache_ttl=int(env.get("CACHE_TTL_SECONDS", str(DEFAULT_CACHE_TTL_SECONDS))),
            weeks_ahead=int(env.get("WEEKS_AHEAD", str(DEFAULT_WEEKS_AHEAD))),
            tz=ZoneInfo(env.get("TIMEZONE", DEFAULT_TIMEZONE)),
            access_token=env.get("ACCESS_TOKEN", ""),
            require_auth=env.get("REQUIRE_AUTH", "true").lower()
            in ("1", "true", "yes"),
            uid_domain=env.get("UID_DOMAIN", DEFAULT_UID_DOMAIN),
        )
        if settings.require_auth and not settings.access_token:
            log.critical(
                "ACCESS_TOKEN is not set but REQUIRE_AUTH is true. "
                "Set ACCESS_TOKEN or set REQUIRE_AUTH=false for local development."
            )
            sys.exit(1)
        return settings


def configure_logging() -> None:
    """The log format the app has always used. Called by the entry points, never on import."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
