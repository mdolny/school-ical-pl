"""T4: errors, the token ladder, the login breaker and the empty-feed guard (AC2.1, AC2.2).

Breaker numbers under test: after a refused login (or a portal that no longer looks right) the next
password login waits 15 min, then 1 h, then 6 h (and stays at 6 h); a timeout or 5xx pauses logins
for 60 s. A 503 tells clients to retry after 300 s.
"""

import logging

import pytest
import requests
from conftest import (
    API,
    GOLDEN,
    LOGIN,
    PORTAL,
    TOKEN_URL,
    auth,
    fixture_json,
    fixture_text,
)
from icalendar import Calendar
from responses import matchers

from school_ical_pl import errors
from school_ical_pl.errors import (
    AuthFailed,
    CircuitOpen,
    FeatureUnavailable,
    PortalChanged,
    RateLimited,
    TokenExpired,
    UpstreamError,
    UpstreamUnavailable,
)

FRESH = f"{PORTAL}/api/v3/SynergiaAccounts/fresh/{LOGIN}"
HOUR = 3600


def _vevents(data: bytes):
    return [c for c in Calendar.from_ical(data).walk() if c.name == "VEVENT"]


def _runtime(client):
    return client.application.extensions["school_ical_pl"]


def _get(client, feed="calendar"):
    return client.get(auth(f"/{LOGIN}/{feed}.ics"))


def _expire_feed(clock):
    clock.advance(1801)


def _timetable_401_then_ok(librus, week="2026-03-02"):
    """First request for `week` answers 401, the next one works; the other weeks always work."""
    from conftest import WEEK_STARTS

    for w in WEEK_STARTS:
        if w == week:
            librus.mock.get(
                f"{API}/Timetables",
                status=401,
                match=[matchers.query_param_matcher({"weekStart": w})],
            )
        librus.mock.get(
            f"{API}/Timetables",
            json=fixture_json(f"api/timetable_{w}.json"),
            match=[matchers.query_param_matcher({"weekStart": w})],
        )


# --- F1: never an empty feed, stale or 503 ------------------------------------------------------------


@pytest.mark.parametrize("feed", ["calendar", "events"])
def test_a_failed_build_serves_the_last_good_feed_marked_stale(
    client, librus, frozen_time, clock, feed
):
    librus.add_all()
    good = _get(client, feed)
    _expire_feed(clock)
    librus.mock.reset()
    librus.add_api("HomeWorks", status=500)
    librus.mock.get(f"{API}/Timetables", status=500)

    response = _get(client, feed)

    assert response.status_code == 200 and response.data == good.data
    assert response.headers["Warning"].startswith("110")


@pytest.mark.parametrize("feed", ["calendar", "events"])
def test_with_no_good_feed_the_answer_is_503_with_retry_after_and_nothing_is_cached(
    client, librus, frozen_time, clock, feed
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    librus.add_lookups()
    librus.add_api("HomeWorks", status=500)
    librus.mock.get(f"{API}/Timetables", status=500)

    response = _get(client, feed)

    assert response.status_code == 503 and response.headers["Retry-After"] == "300"
    rt = _runtime(client)
    caches = rt.state.caches if feed == "calendar" else rt.state.event_caches
    assert caches[LOGIN].ics is None


def test_a_feed_that_failed_once_is_built_properly_on_the_next_request(
    client, librus, frozen_time, clock
):
    librus.add_all()
    librus.mock.replace("GET", f"{API}/HomeWorks", status=500)
    assert _get(client, "events").status_code == 503
    librus.mock.replace(
        "GET", f"{API}/HomeWorks", json=fixture_json("api/homeworks.json")
    )

    response = _get(client, "events")

    assert response.status_code == 200 and _vevents(response.data)


def test_a_required_section_without_its_key_is_a_failure_not_an_empty_list(
    client, librus, frozen_time, clock
):
    librus.add_all()
    librus.mock.replace("GET", f"{API}/HomeWorks", json={"Unexpected": []})

    assert _get(client, "events").status_code == 503


def test_a_timetable_response_without_its_key_is_a_failure(
    client, librus, frozen_time, clock
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    librus.mock.get(f"{API}/Timetables", json={"Unexpected": {}})

    assert _get(client).status_code == 503


def test_a_legitimately_empty_section_is_fine(client, librus, frozen_time, clock):
    librus.add_all()
    librus.mock.replace("GET", f"{API}/HomeWorks", json={"HomeWorks": []})

    response = _get(client, "events")

    assert response.status_code == 200
    assert not [e for e in _vevents(response.data) if "event" in str(e["UID"])]


def test_a_403_on_an_optional_section_is_logged_once_per_child_and_endpoint(
    client, librus, frozen_time, clock, caplog
):
    librus.add_all()
    librus.mock.replace("GET", f"{API}/SchoolFreeDays", status=403)
    caplog.set_level(logging.INFO)

    assert _get(client, "events").status_code == 200
    _expire_feed(clock)
    assert _get(client, "events").status_code == 200

    assert caplog.text.count("SchoolFreeDays is not available") == 1


def test_a_403_on_a_required_section_fails_the_build(
    client, librus, frozen_time, clock
):
    librus.add_all()
    librus.mock.replace("GET", f"{API}/HomeWorks", status=403)

    assert _get(client, "events").status_code == 503


# --- F2: a 401 renews the API token before any password login ----------------------------------------


def test_an_api_401_renews_the_api_token_and_does_not_log_in_with_the_password(
    client, librus, frozen_time, clock
):
    librus.add_all()
    good = _get(client)
    _expire_feed(clock)
    librus.mock.reset()
    librus.add_fresh_token()
    _timetable_401_then_ok(librus)

    response = _get(client)

    assert response.status_code == 200 and response.data == good.data
    assert librus.calls_to("fresh/") == 1
    assert librus.calls_to("login/action") == 0
    assert librus.calls_to("oauth2/access_token") == 0


def test_a_retry_resets_the_token_age(client, librus, frozen_time, clock):
    librus.add_all()
    _get(client)
    clock.advance(4 * HOUR)  # the first token is 4 h old: still valid on its own
    librus.mock.reset()
    librus.add_fresh_token()
    _timetable_401_then_ok(librus)
    assert _get(client).status_code == 200  # the 401 renews the token at t0 + 4 h
    assert librus.calls_to("fresh/") == 1

    clock.advance(
        4 * HOUR
    )  # t0 + 8 h: 4 h after the renewal, 8 h after the first token

    assert _get(client).status_code == 200
    assert (
        librus.calls_to("fresh/") == 1
    )  # no new token: the age counts from the renewal


def test_when_the_portal_refresh_token_works_the_ladder_stops_before_the_password(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client)
    clock.advance(5 * HOUR + 1)  # the feed and the API token have both expired
    librus.mock.reset()
    librus.mock.get(FRESH, status=401)  # the portal token is stale ...
    librus.add_portal_refresh()  # ... and its refresh token still works
    librus.add_fresh_token()
    librus.add_timetable()

    assert _get(client).status_code == 200
    assert librus.calls_to("login/action") == 0
    assert librus.calls_to("oauth2/access_token") == 1  # the refresh only


def test_the_password_is_the_last_step_of_the_ladder(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client)
    clock.advance(5 * HOUR + 1)  # the feed and the API token have both expired
    librus.mock.reset()
    librus.mock.get(FRESH, status=401)  # the portal token is stale ...
    librus.add_portal_refresh(status=400)  # ... and the refresh token is dead
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_fresh_token()
    librus.add_timetable()

    response = _get(client)

    urls = [c.request.url for c in librus.mock.calls]
    refresh = next(i for i, u in enumerate(urls) if u.endswith("oauth2/access_token"))
    login = next(i for i, u in enumerate(urls) if "login/action" in u)
    assert response.status_code == 200 and refresh < login
    assert librus.calls_to("login/action") == 1


def test_a_401_that_survives_every_step_is_a_503_and_not_a_loop(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client)
    _expire_feed(clock)
    librus.mock.reset()
    librus.add_fresh_token()
    librus.mock.get(f"{API}/Timetables", status=401)

    assert _get(client).status_code == 200  # stale
    assert librus.calls_to("Timetables") == 2  # the call and one retry
    assert librus.calls_to("login/action") == 0


def test_a_dead_portal_token_on_the_account_list_is_fixed_by_one_login(
    client, librus, frozen_time, clock
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.mock.get(f"{PORTAL}/api/v3/SynergiaAccounts", status=401)
    librus.add_portal_refresh(status=400)
    librus.mock.replace("GET", f"{PORTAL}/api/v3/SynergiaAccounts", status=401)
    # after the login the account list answers
    librus.add_accounts()

    assert client.get(auth("/")).status_code == 200
    assert librus.calls_to("login/action") == 2  # the first sign-in and the repair


# --- F3: the password login is throttled -------------------------------------------------------------


def _bad_password(librus):
    librus.add_portal_login(login_status=200)


def test_refused_logins_back_off_15_minutes_then_1_hour_then_6_hours(
    client, librus, frozen_time, clock
):
    _bad_password(librus)
    rt = _runtime(client)
    waits = []
    for expected_wait in (900, 3600, 21600, 21600):
        assert client.get(auth("/")).status_code == 503
        waits.append(round(rt.state.login_blocked_until - clock.now))
        assert waits[-1] == expected_wait
        attempts = librus.calls_to("login/action")
        clock.advance(expected_wait - 1)
        assert client.get(auth("/")).status_code == 503  # still closed
        assert librus.calls_to("login/action") == attempts  # no password was sent
        clock.advance(2)
    assert waits == [900, 3600, 21600, 21600]
    assert librus.calls_to("login/action") == 4


def test_many_requests_during_an_outage_send_the_password_once(
    client, librus, frozen_time, clock
):
    _bad_password(librus)

    for _ in range(10):
        assert _get(client).status_code == 503

    assert librus.calls_to("login/action") == 1


def test_a_good_login_closes_the_breaker(client, librus, frozen_time, clock):
    _bad_password(librus)
    assert client.get(auth("/")).status_code == 503
    librus.mock.reset()
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    clock.advance(901)

    assert client.get(auth("/")).status_code == 200
    state = _runtime(client).state
    assert (state.login_failures, state.login_blocked_until) == (0, None)


def test_a_transient_login_failure_pauses_logins_for_a_minute_only(
    client, librus, frozen_time, clock
):
    librus.mock.get(f"{PORTAL}/konto-librus/redirect/dru", status=500)

    assert client.get(auth("/")).status_code == 503
    assert client.get(auth("/")).status_code == 503
    assert librus.calls_to("redirect/dru") == 1  # paused

    clock.advance(61)
    assert client.get(auth("/")).status_code == 503
    assert librus.calls_to("redirect/dru") == 2
    assert _runtime(client).state.login_failures == 0  # not a refusal: no escalation


def test_a_portal_that_changed_opens_the_breaker(client, librus, frozen_time, clock):
    librus.add_portal_login(code=None)  # the redirect chain ends without a code ...
    librus.mock.get(f"{PORTAL}/konto-librus/login", status=200)  # ... on a plain page

    assert client.get(auth("/")).status_code == 503
    assert client.get(auth("/")).status_code == 503

    assert _runtime(client).state.login_failures == 1
    assert librus.calls_to("login/action") == 1


# --- First request on a freshly booted host ---------------------------------------------------------


def test_lookups_are_loaded_on_the_first_events_request_of_a_young_host(
    client, librus, frozen_time, clock
):
    clock.now = 100.0
    librus.add_all()

    response = _get(client, "events")

    assert response.status_code == 200
    assert librus.calls_to("Subjects") == 1 and librus.calls_to("Users") == 1
    assert response.data == (GOLDEN / "events.ics").read_bytes()  # names were resolved


# --- Security L3: nothing secret in the logs ---------------------------------------------------------

SECRETS = (
    "secret-code-123",
    "leaky-hop",
    "app://",
    "fake-portal-access",
    "fake-portal-refresh",
    "fake-api-token",
    "test-password",
    "test-access-token",
)


def _assert_log_is_clean(caplog):
    for secret in SECRETS:
        assert secret not in caplog.text, secret
    assert "https://" not in caplog.text


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param(
            lambda librus: (
                librus.add_portal_login(code="secret-code-123", hops=2),
                librus.add_portal_token(status=500),
            ),
            id="token-exchange-fails-after-a-code",
        ),
        pytest.param(
            lambda librus: librus.add_portal_login(
                first_location="/leaky-hop?code=secret-code-123"
            ),
            id="relative-redirect",
        ),
        pytest.param(
            lambda librus: librus.add_portal_login(code=None, hops=2),
            id="chain-without-a-code",
        ),
        pytest.param(lambda librus: None, id="nothing-mocked-connection-errors"),
    ],
)
def test_login_failures_log_no_redirect_location_code_token_or_url(
    client, librus, frozen_time, clock, caplog, setup
):
    caplog.set_level(logging.DEBUG)
    setup(librus)

    assert client.get(auth("/")).status_code == 503
    assert _get(client).status_code == 503

    _assert_log_is_clean(caplog)


def test_api_failures_log_no_token_or_url(client, librus, frozen_time, clock, caplog):
    caplog.set_level(logging.DEBUG)
    librus.add_all()
    _get(client)
    _get(client, "events")
    _expire_feed(clock)
    librus.mock.reset()
    librus.add_fresh_token()
    librus.mock.get(f"{API}/Timetables", body=requests.ConnectionError("boom"))
    librus.add_api("HomeWorks", status=500)

    assert _get(client).status_code == 200  # stale
    assert _get(client, "events").status_code == 200  # stale

    _assert_log_is_clean(caplog)


# --- errors.py ---------------------------------------------------------------------------------------


class _Resp:
    def __init__(self, status=200, headers=None, payload=None, bad_json=False):
        self.status_code = status
        self.headers = headers or {}
        self._payload, self._bad = payload, bad_json

    def json(self):
        if self._bad:
            raise ValueError("no json")
        return self._payload


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, TokenExpired),
        (403, FeatureUnavailable),
        (404, FeatureUnavailable),
        (429, RateLimited),
        (500, UpstreamUnavailable),
        (503, UpstreamUnavailable),
        (400, UpstreamError),
        (418, UpstreamError),
    ],
)
def test_http_statuses_map_to_the_error_classes(status, expected):
    with pytest.raises(UpstreamError) as caught:
        errors.check_status(_Resp(status), "thing")

    assert type(caught.value) is expected
    assert str(caught.value) == f"thing: HTTP {status}"


def test_a_success_status_raises_nothing():
    errors.check_status(_Resp(200), "thing")
    errors.check_status(_Resp(302), "thing")


def test_rate_limited_keeps_the_servers_retry_after_hint():
    with pytest.raises(RateLimited) as caught:
        errors.check_status(_Resp(429, {"Retry-After": "120"}), "thing")
    assert caught.value.retry_after == 120
    with pytest.raises(RateLimited) as caught:
        errors.check_status(_Resp(429, {"Retry-After": "Wed, 21 Oct"}), "thing")
    assert caught.value.retry_after is None


def test_the_error_classes_are_one_family():
    assert issubclass(RateLimited, UpstreamUnavailable)
    assert issubclass(CircuitOpen, AuthFailed)
    for cls in (
        UpstreamUnavailable,
        TokenExpired,
        AuthFailed,
        PortalChanged,
        FeatureUnavailable,
    ):
        assert issubclass(cls, UpstreamError)


def test_a_network_error_becomes_unavailable_without_the_url():
    def boom():
        raise requests.ConnectionError(
            "HTTPSConnectionPool(host='portal.librus.pl'): ?code=abc"
        )

    with pytest.raises(UpstreamUnavailable) as caught:
        errors.send("step", boom)

    assert str(caught.value) == "step: ConnectionError"
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_json_object_accepts_objects_only():
    assert errors.json_object(_Resp(payload={"a": 1}), "x") == {"a": 1}
    for response in (_Resp(bad_json=True), _Resp(payload=[1])):
        with pytest.raises(PortalChanged):
            errors.json_object(response, "x")


# --- Portal edges ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("setup", "error"),
    [
        (lambda librus: librus.add_portal_token(status=401), "token exchange"),
        (lambda librus: librus.mock.post(TOKEN_URL, json={"unexpected": 1}), "keys"),
        (lambda librus: librus.mock.post(TOKEN_URL, body="<html>", status=200), "JSON"),
        (lambda librus: librus.mock.post(TOKEN_URL, status=429), "429"),
    ],
)
def test_a_bad_token_exchange_is_a_503(
    client, librus, frozen_time, clock, setup, error
):
    librus.add_portal_login()
    setup(librus)

    assert client.get(auth("/")).status_code == 503


def test_a_malformed_account_list_is_a_503(client, librus, frozen_time, clock):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.mock.get(f"{PORTAL}/api/v3/SynergiaAccounts", json={"accounts": [{"x": 1}]})

    assert client.get(auth("/")).status_code == 503


def test_a_fresh_token_response_without_the_token_is_a_503(
    client, librus, frozen_time, clock
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.mock.get(FRESH, json={"unexpected": 1})

    assert _get(client).status_code == 503


def test_a_failing_portal_refresh_with_a_server_error_is_a_503_without_a_login(
    client, librus, frozen_time, clock
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.mock.get(FRESH, status=401)
    librus.add_portal_refresh(status=500)

    assert _get(client).status_code == 503
    assert librus.calls_to("login/action") == 1


def test_a_server_error_on_the_login_post_is_transient_and_not_a_refusal(
    client, librus, frozen_time, clock
):
    librus.add_portal_login(login_status=500)

    assert client.get(auth("/")).status_code == 503
    state = _runtime(client).state
    assert state.login_failures == 0  # a 5xx is not "wrong password": no escalation
    assert state.login_blocked_until == clock.now + 60


# --- Optional sections: only "you do not have this" (403/404) may drop one ---------------------------


@pytest.mark.parametrize("endpoint", ["ParentTeacherConferences", "SchoolFreeDays"])
@pytest.mark.parametrize(
    "failure",
    [{"status": 500}, {"status": 429}, {"body": requests.Timeout("slow")}],
    ids=["500", "429", "timeout"],
)
def test_a_passing_failure_on_an_optional_section_is_not_cached_as_a_thinner_feed(
    client, librus, frozen_time, clock, endpoint, failure
):
    librus.add_all()
    good = _get(client, "events")
    clock.advance(24 * HOUR + 1)  # past the longest section TTL (free days)
    librus.add_portal_refresh()
    librus.mock.replace("GET", f"{API}/{endpoint}", **failure)

    stale = _get(client, "events")

    assert stale.status_code == 200 and stale.data == good.data
    assert stale.headers["Warning"].startswith("110")
    assert _runtime(client).state.event_caches[LOGIN].ts < clock.now  # not re-cached


def test_a_passing_failure_on_an_optional_section_with_no_good_feed_is_a_503(
    client, librus, frozen_time, clock
):
    librus.add_all()
    librus.mock.replace("GET", f"{API}/SchoolFreeDays", status=500)

    assert _get(client, "events").status_code == 503
    assert _runtime(client).state.event_caches[LOGIN].ics is None


# --- 429 Retry-After is honoured, capped at one hour --------------------------------------------------


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Retry-After": "120"}, "120"),
        ({"Retry-After": "999999"}, "3600"),
        ({"Retry-After": "0"}, "300"),
        ({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, "300"),
        ({}, "300"),
    ],
)
def test_a_rate_limited_build_tells_clients_the_servers_retry_after(
    client, librus, frozen_time, clock, headers, expected
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    librus.mock.get(f"{API}/Timetables", status=429, headers=headers)

    response = _get(client)

    assert response.status_code == 503
    assert response.headers["Retry-After"] == expected


@pytest.mark.parametrize(
    ("retry_after", "pause"),
    [("600", 600), ("999999", 3600), ("5", 60), (None, 60)],
    ids=["honoured", "capped", "never-below-the-default", "no-header"],
)
@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("GET", f"{PORTAL}/konto-librus/redirect/dru"),
        ("POST", f"{PORTAL}/konto-librus/login/action"),
    ],
    ids=["login-page", "login-post"],
)
def test_a_rate_limited_login_pauses_for_the_servers_retry_after(
    client, librus, frozen_time, clock, method, url, retry_after, pause
):
    if method == "POST":
        librus.mock.get(
            f"{PORTAL}/konto-librus/redirect/dru",
            body=fixture_text("portal/authorize.html"),
        )
    headers = {"Retry-After": retry_after} if retry_after else {}
    librus.mock.add(method, url, status=429, headers=headers)

    response = client.get(auth(f"/{LOGIN}/calendar.ics"))

    state = _runtime(client).state
    assert state.login_blocked_until == clock.now + pause
    assert state.login_failures == 0  # rate limited is not "refused": no escalation
    assert response.headers["Retry-After"] == (
        str(min(int(retry_after), 3600)) if retry_after else "300"
    )


def test_a_rate_limited_redirect_hop_is_not_a_changed_portal(
    client, librus, frozen_time, clock
):
    librus.add_portal_login(first_location=f"{PORTAL}/konto-librus/busy")
    librus.mock.get(f"{PORTAL}/konto-librus/busy", status=429)

    assert client.get(auth("/")).status_code == 503
    assert _runtime(client).state.login_failures == 0
