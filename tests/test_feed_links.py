"""T7: opaque feed URLs, per-feed link tokens, ETag/304 and the startup rules around them.

AC3.1 (opaque, revocable per-feed tokens, constant-time compare, minimum length), AC3.3 (bad or
non-ASCII tokens are 401/404, never 500), security M1, M2 and L1.
"""

import dataclasses
import hashlib
import hmac
from datetime import timedelta
from urllib.parse import parse_qs, quote, urlsplit

import pytest
import time_machine
from conftest import (
    API,
    FROZEN_NOW,
    LOGIN,
    LOGIN_2,
    TEST_ACCESS_TOKEN,
    TEST_SETTINGS,
    auth,
)

from school_ical_pl import links
from school_ical_pl.config import Settings
from school_ical_pl.web.app import create_app

KINDS = ("calendar", "events")
CANONICAL = [f"/feeds/{'0' * 32}/{kind}.ics" for kind in KINDS]
LEGACY = [f"/{LOGIN}/{kind}.ics" for kind in KINDS]
EMAIL = TEST_SETTINGS.librus_email
ENV = {
    "LIBRUS_EMAIL": EMAIL,
    "LIBRUS_PASS": "x",
    "ACCESS_TOKEN": TEST_ACCESS_TOKEN,
}


def _feed_id(login, secret=TEST_ACCESS_TOKEN, account=EMAIL):
    message = f"{account}|{login}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()[:32]


def _client(clock, **settings):
    app = create_app(
        dataclasses.replace(TEST_SETTINGS, **settings), clock=clock.monotonic
    )
    return app.test_client()


def _per_feed(clock, **settings):
    return _client(clock, feed_tokens_mode="per-feed", **settings)


def _index(client):
    response = client.get(auth("/"))
    assert response.status_code == 200
    return response.get_json()["calendars"]


def _token(url):
    return parse_qs(urlsplit(url).query)["token"][0]


def _with_token(path, token):
    return f"{path}?token={quote(token)}"


# --- Canonical URLs ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_the_index_gives_urls_that_name_no_login_and_serve_the_same_feed(
    client, librus, frozen_time, kind
):
    librus.add_all()

    entry = _index(client)[LOGIN]
    url = entry["timetable_url" if kind == "calendar" else "events_url"]

    assert entry["feed_id"] == _feed_id(LOGIN)
    assert url == auth(f"/feeds/{_feed_id(LOGIN)}/{kind}.ics")
    assert LOGIN not in url
    canonical = client.get(url)
    legacy = client.get(auth(f"/{LOGIN}/{kind}.ics"))
    assert canonical.status_code == legacy.status_code == 200
    assert canonical.data == legacy.data
    assert canonical.headers["Content-Disposition"] == (
        f'attachment; filename="{kind}.ics"'
    )


def test_a_feed_id_depends_on_the_secret_the_account_and_the_child():
    ids = {
        links.feed_id(TEST_SETTINGS, LOGIN),
        links.feed_id(TEST_SETTINGS, LOGIN_2),
        links.feed_id(dataclasses.replace(TEST_SETTINGS, librus_email="b@x.y"), LOGIN),
        links.feed_id(dataclasses.replace(TEST_SETTINGS, access_token="z" * 32), LOGIN),
    }

    assert len(ids) == 4
    shouting = dataclasses.replace(TEST_SETTINGS, librus_email=f" {EMAIL.upper()} ")
    assert links.feed_id(shouting, LOGIN) == _feed_id(LOGIN)


@pytest.mark.parametrize("path", CANONICAL)
@pytest.mark.parametrize("query", ["", "?token=", "?token=wrong"])
def test_a_canonical_feed_needs_a_token_before_anything_goes_upstream(
    client, librus, path, query
):
    librus.add_all()

    assert client.get(path + query).status_code == 401
    assert len(librus.mock.calls) == 0


@pytest.mark.parametrize(
    "path",
    [*CANONICAL, f"/feeds/{_feed_id(LOGIN)}/grades.ics", "/feeds/x/calendar.ics"],
)
def test_an_unknown_feed_is_a_404(client, librus, frozen_time, path):
    librus.add_all()

    assert client.get(auth(path)).status_code == 404


def test_the_token_in_an_index_url_is_url_encoded(clock, librus, frozen_time):
    awkward = "a+b&c#d=e " * 4
    http = _client(clock, access_token=awkward)
    librus.add_all()

    index = http.get(_with_token("/", awkward)).get_json()["calendars"]

    url = index[LOGIN]["events_url"]
    assert _token(url) == awkward
    assert http.get(url).status_code == 200


# --- Per-feed tokens --------------------------------------------------------------------------


def _urls(index):
    return {
        (login, field): index[login][field]
        for login in (LOGIN, LOGIN_2)
        for field in ("timetable_url", "events_url")
    }


def test_per_feed_every_feed_has_its_own_token_that_opens_only_it(
    clock, librus, frozen_time
):
    http = _per_feed(clock)
    librus.add_all()

    urls = _urls(_index(http))
    tokens = {key: _token(url) for key, url in urls.items()}

    assert len(set(tokens.values())) == 4
    assert all(len(t) >= 32 and t != TEST_ACCESS_TOKEN for t in tokens.values())
    for key in ((LOGIN, "timetable_url"), (LOGIN, "events_url")):
        path = urlsplit(urls[key]).path
        for other, token in tokens.items():
            status = http.get(_with_token(path, token)).status_code
            assert status == (200 if other == key else 401), (key, other)


@pytest.mark.parametrize("path", [*CANONICAL, *LEGACY])
def test_per_feed_the_access_token_opens_no_feed(clock, librus, path):
    http = _per_feed(clock)
    librus.add_all()

    assert http.get(auth(path)).status_code == 401
    assert len(librus.mock.calls) == 0


def test_per_feed_the_legacy_route_takes_that_feeds_token(clock, librus, frozen_time):
    http = _per_feed(clock)
    librus.add_all()
    token = _token(_index(http)[LOGIN]["events_url"])

    assert http.get(_with_token(f"/{LOGIN}/events.ics", token)).status_code == 200
    assert http.get(_with_token(f"/{LOGIN}/calendar.ics", token)).status_code == 401
    assert http.get(_with_token("/", token)).status_code == 401
    assert http.get(_with_token("/health", token)).get_json() == {"status": "ok"}


def test_raising_a_feeds_revision_revokes_only_that_link(clock, librus, frozen_time):
    librus.add_all()
    before = _urls(_index(_per_feed(clock)))

    revoked = {f"{_feed_id(LOGIN)}/events": 1}
    http = _per_feed(clock, token_revisions=revoked)
    after = _urls(_index(http))

    old, new = before[LOGIN, "events_url"], after[LOGIN, "events_url"]
    assert urlsplit(old).path == urlsplit(new).path
    assert http.get(old).status_code == 401
    assert http.get(new).status_code == 200
    assert http.get(before[LOGIN, "timetable_url"]).status_code == 200
    again = _per_feed(clock, token_revisions={f"{_feed_id(LOGIN)}/events": 2})
    assert again.get(new).status_code == 401


def test_a_revision_for_a_feed_that_does_not_exist_is_reported(
    clock, librus, frozen_time, caplog
):
    http = _per_feed(clock, token_revisions={f"{'0' * 32}/events": 1})
    librus.add_all()

    _index(http)

    assert "FEED_TOKEN_REVISIONS names 1 unknown feed" in caplog.text


# --- Constant time, and never a 500 (L1) -------------------------------------------------------


def test_tokens_are_compared_as_bytes_in_constant_time(monkeypatch):
    compared = []
    monkeypatch.setattr(
        links.hmac, "compare_digest", lambda a, b: compared.append((a, b)) or False
    )

    assert links.token_matches("ą", "expected") is False
    assert compared == [("ą".encode(), b"expected")]


@pytest.mark.parametrize("path", ["/", *CANONICAL, *LEGACY, "/health"])
@pytest.mark.parametrize("mode", ["shared", "per-feed"])
@pytest.mark.parametrize(
    "query", ["token=%C4%85", "token=%FF%FE", "token=\xff\xfe", "token=%ED%A0%80"]
)
def test_a_non_ascii_token_is_refused_not_an_error(clock, librus, path, mode, query):
    http = _client(clock, feed_tokens_mode=mode)

    response = http.get(path, environ_overrides={"QUERY_STRING": query})

    assert response.status_code == (200 if path == "/health" else 401)
    if path == "/health":
        assert response.get_json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/feeds/\xc4\x85/calendar.ics", "/\xff/events.ics"])
def test_a_non_ascii_path_is_refused_not_an_error(client, librus, frozen_time, path):
    librus.add_all()

    without = client.get("/x", environ_overrides={"PATH_INFO": path})
    given = client.get(auth("/x"), environ_overrides={"PATH_INFO": path})

    assert (without.status_code, given.status_code) == (401, 404)


# --- ETag and 304 -----------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_a_feed_has_an_etag_and_answers_304_while_it_is_unchanged(
    client, librus, clock, kind
):
    librus.add_all()
    url = auth(f"/{LOGIN}/{kind}.ics")
    with time_machine.travel(FROZEN_NOW, tick=False):
        first = client.get(url)
    tag = first.headers["ETag"]
    clock.advance(1860)
    calls = len(librus.mock.calls)
    with time_machine.travel(FROZEN_NOW + timedelta(minutes=31), tick=False):
        again = client.get(url, headers={"If-None-Match": tag})
        other = client.get(url, headers={"If-None-Match": '"something-else"'})

    assert len(librus.mock.calls) > calls
    assert tag == f'"{hashlib.sha256(first.data).hexdigest()}"'
    assert first.headers["Cache-Control"] == "private, max-age=900"
    assert (again.status_code, again.data) == (304, b"")
    assert again.headers["ETag"] == tag
    assert (other.status_code, other.data) == (200, first.data)


def test_a_stale_feed_has_the_same_etag_and_keeps_its_warning_on_304(
    client, librus, frozen_time, clock
):
    librus.add_all()
    url = auth(f"/{LOGIN}/events.ics")
    tag = client.get(url).headers["ETag"]
    librus.mock.replace("GET", f"{API}/HomeWorks", status=500)
    clock.advance(1860)

    stale = client.get(url)
    unchanged = client.get(url, headers={"If-None-Match": tag})

    assert (stale.status_code, stale.headers["ETag"]) == (200, tag)
    assert stale.headers["Warning"] == '110 - "Response is stale"'
    assert (unchanged.status_code, unchanged.headers["Warning"]) == (
        304,
        stale.headers["Warning"],
    )


# --- Startup rules ----------------------------------------------------------------------------


def _refused(env, caplog):
    with pytest.raises(SystemExit) as stop:
        Settings.from_env(env)
    assert stop.value.code == 1
    return caplog.text


@pytest.mark.parametrize("required", ["true", "false"])
def test_a_token_shorter_than_32_characters_is_refused(caplog, required):
    env = {**ENV, "ACCESS_TOKEN": "s" * 31, "REQUIRE_AUTH": required}

    text = _refused(env, caplog)

    assert "at least 32 characters" in text and "s" * 31 not in text
    with pytest.raises(ValueError, match="access_token"):
        create_app(dataclasses.replace(TEST_SETTINGS, access_token="s" * 31))
    assert Settings.from_env({**env, "ACCESS_TOKEN": "s" * 32}).access_token


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"FEED_TOKENS_MODE": "perfeed"}, "FEED_TOKENS_MODE must be"),
        (
            {
                "FEED_TOKENS_MODE": "shared",
                "FEED_TOKEN_REVISIONS": f"{'a' * 32}/events=1",
            },
            "needs FEED_TOKENS_MODE",
        ),
        (
            {
                "ACCESS_TOKEN": "",
                "REQUIRE_AUTH": "false",
                "FEED_TOKEN_REVISIONS": f"{'a' * 32}/events=1",
            },
            "needs ACCESS_TOKEN",
        ),
    ],
)
def test_token_settings_that_cannot_work_are_refused(caplog, extra, message):
    assert message in _refused({**ENV, **extra}, caplog)
    with pytest.raises(ValueError, match=message):
        create_app(
            dataclasses.replace(
                TEST_SETTINGS,
                access_token=extra.get("ACCESS_TOKEN", TEST_ACCESS_TOKEN),
                require_auth=extra.get("REQUIRE_AUTH") != "false",
                feed_tokens_mode=extra.get("FEED_TOKENS_MODE", "per-feed"),
                token_revisions=(
                    {f"{'a' * 32}/events": 1} if "FEED_TOKEN_REVISIONS" in extra else {}
                ),
            )
        )


@pytest.mark.parametrize(
    "value",
    [
        "events=1",
        f"{'a' * 32}/grades=1",
        f"{'a' * 32}/events=0",
        f"{'a' * 32}/events",
        f"{'a' * 31}/events=1",
        f"{'a' * 32}/events=1,{'a' * 32}/events=2",
    ],
)
def test_malformed_revisions_are_refused_without_being_echoed(caplog, value):
    env = {**ENV, "FEED_TOKENS_MODE": "per-feed", "FEED_TOKEN_REVISIONS": value}

    text = _refused(env, caplog)

    assert "FEED_TOKEN_REVISIONS" in text and value not in text


def test_revisions_and_mode_are_read_from_the_environment():
    env = {
        **ENV,
        "FEED_TOKENS_MODE": "per-feed",
        "FEED_TOKEN_REVISIONS": f" {'a' * 32}/events=2, {'b' * 32}/calendar=1,",
    }

    settings = Settings.from_env(env)

    assert settings.feed_tokens_mode == "per-feed"
    assert settings.token_revisions == {
        f"{'a' * 32}/events": 2,
        f"{'b' * 32}/calendar": 1,
    }
    shared = Settings.from_env({**ENV, "FEED_TOKENS_MODE": "shared"})
    assert shared.feed_tokens_mode == "shared"


def test_by_default_every_feed_has_its_own_token(clock, librus):
    settings = Settings.from_env(ENV)

    http = create_app(settings, clock=clock.monotonic).test_client()

    assert settings.feed_tokens_mode == "per-feed"
    assert Settings(librus_email=EMAIL, librus_pass="x").feed_tokens_mode == "per-feed"
    assert http.get(auth(f"/{LOGIN}/calendar.ics")).status_code == 401


def test_with_auth_off_and_no_access_token_feeds_are_open_and_carry_no_token(
    clock, librus, frozen_time
):
    librus.add_all()
    env = {**ENV, "ACCESS_TOKEN": "", "REQUIRE_AUTH": "false"}
    http = create_app(Settings.from_env(env), clock=clock.monotonic).test_client()

    urls = [
        calendar[name]
        for calendar in http.get("/").get_json()["calendars"].values()
        for name in ("timetable_url", "events_url")
    ]

    assert urls
    assert all("?" not in url for url in urls)
    assert http.get(urls[0]).status_code == 200
