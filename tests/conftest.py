"""Shared harness for the characterization tests.

The app is built with `create_app(settings, clock=...)` from fake settings, so nothing here depends
on the process environment. Every Librus endpoint is mocked with `responses`; sockets are blocked.
"""

import itertools
import json
import os
import socket
import types
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import responses
import time_machine
from responses import matchers

from school_ical_pl.config import Settings
from school_ical_pl.web.app import create_app

TEST_ACCESS_TOKEN = "test-access-token-0123456789abcdef"  # 32 at least
TEST_SETTINGS = Settings(
    librus_email="parent@example.invalid",
    librus_pass="test-password",
    access_token=TEST_ACCESS_TOKEN,
    require_auth=True,
    feed_tokens_mode="shared",  # one token for `auth()`; per-feed has its own tests
    uid_scheme="v1",  # most tests read the readable UIDs; v2 has its own tests and golden files
)

FIXTURES = Path(__file__).parent / "fixtures"
GOLDEN = Path(__file__).parent / "golden"

# Wednesday 2026-03-04, 10:00 in Warsaw: the timetable weeks start on 03-02, 03-09, 03-16, 03-23,
# and the events window is 2026-02-18 .. 2026-04-01.
FROZEN_NOW = datetime(2026, 3, 4, 10, 0, tzinfo=ZoneInfo("Europe/Warsaw"))
LOGIN = "7000101"  # first synthetic child ("Ala Testowa")
LOGIN_2 = "7000102"  # second synthetic child, listed in the accounts but without calendar data
WEEK_STARTS = ("2026-03-02", "2026-03-09", "2026-03-16", "2026-03-23")

PORTAL = "https://portal.librus.pl"
API = "https://api.librus.pl/2.0"
TOKEN_URL = f"{PORTAL}/oauth2/access_token"


def fixture_text(relative: str) -> str:
    return (FIXTURES / relative).read_text(encoding="utf-8")


def fixture_json(relative: str):
    return json.loads(fixture_text(relative))


# --- Isolation ----------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Fail loudly if anything tries to open a real socket (`responses` never needs one)."""

    def refuse(*args, **kwargs):
        raise RuntimeError("Network access is blocked in tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


class FakeClock:
    """Passed to `create_app(clock=...)` in place of `time.monotonic`, so ages are controllable."""

    def __init__(self, start: float = 1_000_000.0):
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def frozen_time():
    with time_machine.travel(FROZEN_NOW, tick=False):
        yield FROZEN_NOW


# --- Mocked Librus --------------------------------------------------------------------------------


class Librus:
    """Registers the mocked endpoints on a `responses` mock. Call the `add_*` methods you need."""

    def __init__(self, mock: responses.RequestsMock):
        self.mock = mock

    def add_portal_login(
        self,
        *,
        hops: int = 1,
        code: str | None = "synthetic-code",
        authorize_html: str | None = None,
        login_status: int = 302,
        first_location: str | None = None,
    ) -> None:
        """authorize page, the login POST, `hops` extra HTTP redirects, then app://librus?code=.

        `code=None` ends the chain on a plain page (no code); `login_status=200` is what Librus
        answers to bad credentials (no redirect at all).
        """
        self.mock.get(
            f"{PORTAL}/konto-librus/redirect/dru",
            body=authorize_html
            if authorize_html is not None
            else fixture_text("portal/authorize.html"),
            content_type="text/html; charset=utf-8",
        )
        final = (
            f"app://librus?code={code}&state=x"
            if code
            else f"{PORTAL}/konto-librus/login"
        )
        chain = [f"{PORTAL}/konto-librus/hop/{n}" for n in range(1, hops + 1)] + [final]
        headers = (
            {"Location": first_location or chain[0]} if login_status == 302 else {}
        )
        self.mock.post(
            f"{PORTAL}/konto-librus/login/action", status=login_status, headers=headers
        )
        for current, nxt in itertools.pairwise(chain):
            self.mock.get(current, status=302, headers={"Location": nxt})

    def add_portal_token(
        self, fixture: str = "portal/token.json", *, status: int = 200
    ) -> None:
        self.mock.post(
            TOKEN_URL,
            json=fixture_json(fixture),
            status=status,
            match=[
                matchers.urlencoded_params_matcher(
                    {"grant_type": "authorization_code"},
                    allow_blank=True,
                    strict_match=False,
                )
            ],
        )

    def add_portal_refresh(
        self, fixture: str = "portal/token_refreshed.json", *, status: int = 200
    ) -> None:
        self.mock.post(
            TOKEN_URL,
            json=fixture_json(fixture),
            status=status,
            match=[
                matchers.urlencoded_params_matcher(
                    {"grant_type": "refresh_token"},
                    allow_blank=True,
                    strict_match=False,
                )
            ],
        )

    def add_accounts(self, **kwargs) -> None:
        self.mock.get(
            f"{PORTAL}/api/v3/SynergiaAccounts",
            json=fixture_json("portal/accounts.json"),
            **kwargs,
        )

    def add_fresh_token(self, login: str = LOGIN, **kwargs) -> None:
        self.mock.get(
            f"{PORTAL}/api/v3/SynergiaAccounts/fresh/{login}",
            json=fixture_json(f"portal/fresh_{login}.json"),
            **kwargs,
        )

    def add_api(self, endpoint: str, fixture: str | None = None, **kwargs) -> None:
        """One API endpoint; `status=500` (no fixture) simulates an upstream failure."""
        if fixture is not None:
            kwargs.setdefault("json", fixture_json(fixture))
        self.mock.get(f"{API}/{endpoint}", **kwargs)

    def add_lookups(self) -> None:
        self.add_api("Subjects", "api/subjects.json")
        self.add_api("Users", "api/users.json")
        self.add_api("HomeWorks/Categories", "api/hw_categories.json")

    def add_events(self) -> None:
        self.add_api("HomeWorks", "api/homeworks.json")
        self.add_api("ParentTeacherConferences", "api/ptc.json")
        self.add_api("SchoolFreeDays", "api/free_days.json")

    def add_homework(self) -> None:
        self.add_api("HomeWorkAssignments", "api/homework_assignments.json")
        self.add_api("Lessons", "api/lessons.json")

    def add_timetable(self, **kwargs) -> None:
        for week in WEEK_STARTS:
            self.mock.get(
                f"{API}/Timetables",
                json=fixture_json(f"api/timetable_{week}.json"),
                match=[matchers.query_param_matcher({"weekStart": week})],
                **kwargs,
            )

    def add_timetable_failure(self, status: int = 500) -> None:
        self.mock.get(f"{API}/Timetables", status=status, body="upstream error")

    def add_all(self) -> None:
        """The happy path: portal login, accounts, the first child's token, lookups, all data."""
        self.add_portal_login()
        self.add_portal_token()
        self.add_accounts()
        self.add_fresh_token()
        self.add_lookups()
        self.add_events()
        self.add_homework()
        self.add_timetable()

    def calls_to(self, url_part: str) -> int:
        return sum(1 for call in self.mock.calls if url_part in call.request.url)


@pytest.fixture
def librus():
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
        yield Librus(mock)


@pytest.fixture
def client(clock):
    app = create_app(TEST_SETTINGS, clock=clock.monotonic)
    app.config["TESTING"] = True
    return app.test_client()


def load_app_copy(monkeypatch, clock: FakeClock, **env: str):
    """Build another app from environment variables, the way the app.py shim does.

    Returns an object with an `.app` attribute. Raises what `Settings.from_env()` raises (KeyError
    for a missing credential, SystemExit(1) for a missing token while auth is required).
    """
    for name in (
        "CACHE_TTL_SECONDS",
        "WEEKS_AHEAD",
        "TIMEZONE",
        "UID_DOMAIN",
        "UID_SCHEME",
        "ACCESS_TOKEN",
        "REQUIRE_AUTH",
        "FEED_TOKENS_MODE",
        "FEED_TOKEN_REVISIONS",
        "FEED_LANG",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    app = create_app(Settings.from_env(), clock=clock.monotonic)
    app.config["TESTING"] = True
    return types.SimpleNamespace(app=app)


def auth(path: str) -> str:
    return f"{path}?token={TEST_ACCESS_TOKEN}"


# --- Golden files ---------------------------------------------------------------------------------


def assert_golden(name: str, actual: bytes) -> None:
    """Compare with tests/golden/<name>. Run with UPDATE_GOLDEN=1 to (re)write it, then review."""
    path = GOLDEN / name
    if os.environ.get("UPDATE_GOLDEN") == "1":
        path.write_bytes(actual)
    assert path.exists(), f"missing golden file {name}; create it with UPDATE_GOLDEN=1"
    assert actual == path.read_bytes(), f"{name} differs from the golden file"
