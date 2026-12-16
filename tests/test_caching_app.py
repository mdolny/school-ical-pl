"""Caching as the app behaves: TTL per endpoint, stale data, child list, lookups and /health."""

import dataclasses
import threading
from datetime import timedelta

import pytest
import requests
import time_machine
from conftest import (
    API,
    FROZEN_NOW,
    LOGIN,
    LOGIN_2,
    PORTAL,
    TEST_ACCESS_TOKEN,
    TEST_SETTINGS,
    TOKEN_URL,
    auth,
    fixture_json,
)

from school_ical_pl.cache import REQUEST_BUDGET_SECONDS, Cache
from school_ical_pl.config import Settings
from school_ical_pl.errors import TokenExpired
from school_ical_pl.portal import (
    fetch_children,
    load_children,
    portal_auth,
    portal_get,
    renew_api_token,
)

MINUTE = 60
HOUR = 3600
DAY = 24 * HOUR
HALF_HOUR = 30 * MINUTE


def _rt(client):
    return client.application.extensions["school_ical_pl"]


def _get(client, feed, **kwargs):
    return client.get(auth(f"/{LOGIN}/{feed}.ics"), **kwargs)


def _calls(librus, suffix):
    return sum(
        1
        for c in librus.mock.calls
        if c.request.url.split("?")[0].endswith(f"/{suffix}")
    )


def _counts(librus):
    names = (
        "HomeWorks",
        "ParentTeacherConferences",
        "SchoolFreeDays",
        "Subjects",
        "SynergiaAccounts",
    )
    return [_calls(librus, name) for name in names]


def _health(client):
    return client.get(auth("/health")).get_json()


# --- TTL per endpoint -------------------------------------------------------------------------------


def test_each_endpoint_is_fetched_again_only_after_its_own_ttl(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client, "events")
    assert _counts(librus) == [1, 1, 1, 1, 1]

    clock.advance(HALF_HOUR + 1)
    _get(client, "events")
    assert _counts(librus) == [2, 2, 1, 1, 1]

    clock.advance(4 * HOUR)
    _get(client, "events")
    assert _counts(librus) == [3, 3, 1, 2, 1]

    clock.advance(DAY)
    _get(client, "events")
    assert _counts(librus) == [4, 4, 2, 3, 2]


def test_the_cached_data_is_filtered_by_the_window_of_the_day_it_is_served(
    client, librus, frozen_time, clock
):
    librus.add_all()
    homeworks = fixture_json("api/homeworks.json")
    late = {"Id": 5999, "Date": "2026-04-02", "Content": "one day past the window"}
    librus.mock.replace(
        "GET",
        f"{API}/HomeWorks",
        json={"HomeWorks": [*homeworks["HomeWorks"], late]},
    )
    assert b"librus-event-7000101-5999" not in _get(client, "events").data
    calls = len(librus.mock.calls)

    with time_machine.travel(FROZEN_NOW + timedelta(days=1), tick=False):
        next_day = _get(client, "events")

    assert b"librus-event-7000101-5999" in next_day.data
    assert len(librus.mock.calls) == calls


def test_a_cache_ttl_below_thirty_minutes_is_raised_to_thirty(caplog):
    env = {
        "LIBRUS_EMAIL": "p@example.invalid",
        "LIBRUS_PASS": "x",
        "ACCESS_TOKEN": TEST_ACCESS_TOKEN,
    }

    assert Settings.from_env({**env, "CACHE_TTL_SECONDS": "60"}).cache_ttl == HALF_HOUR
    assert dataclasses.replace(TEST_SETTINGS, cache_ttl=0).cache_ttl == HALF_HOUR
    assert Settings.from_env({**env, "CACHE_TTL_SECONDS": "3600"}).cache_ttl == HOUR
    assert "30 min" in caplog.text


# --- Stale data -------------------------------------------------------------------------------------


@pytest.mark.parametrize("feed", ["calendar", "events"])
def test_stale_is_served_for_seven_days_and_then_the_answer_is_503(
    client, librus, frozen_time, clock, feed
):
    librus.add_all()
    good = _get(client, feed)
    for url in (f"{API}/HomeWorks", f"{API}/Timetables"):
        librus.mock.remove("GET", url)
        librus.mock.get(url, status=500)

    clock.advance(7 * DAY)
    stale = _get(client, feed)
    clock.advance(1)
    too_old = _get(client, feed)

    assert stale.status_code == 200 and stale.data == good.data
    assert stale.headers["Warning"].startswith("110")
    assert too_old.status_code == 503 and too_old.headers["Retry-After"] == "300"


def test_a_week_that_is_new_and_unavailable_leaves_the_last_good_feed(
    client, librus, frozen_time, clock
):
    librus.add_all()
    good = _get(client, "calendar")

    clock.advance(5 * DAY)  # Monday: the week of 30 March enters; it is not mocked
    with time_machine.travel(FROZEN_NOW + timedelta(days=5), tick=False):
        response = _get(client, "calendar")

    assert response.status_code == 200 and response.data == good.data
    assert response.headers["Warning"].startswith("110")


def test_after_a_timeout_the_same_request_does_not_go_upstream_again(
    client, librus, frozen_time, clock
):
    librus.add_all()
    good = _get(client, "events")
    clock.advance(DAY + 1)
    librus.mock.replace("GET", f"{API}/HomeWorks", body=requests.Timeout("slow"))
    before = _counts(librus)

    response = _get(client, "events")

    assert response.data == good.data
    after = _counts(librus)
    assert after[1:4] == before[1:4]  # conferences, free days, lookups not tried


def test_on_a_threaded_server_the_stale_feed_is_served_while_it_is_refreshed(
    client, librus, frozen_time, clock
):
    tasks = []
    _rt(client).cache = Cache(clock.monotonic, spawn=tasks.append)
    threaded = {"environ_overrides": {"wsgi.multithread": True}}
    librus.add_all()
    _get(client, "calendar", **threaded)
    clock.advance(HALF_HOUR + 1)
    calls = len(librus.mock.calls)

    stale = _get(client, "calendar", **threaded)
    assert stale.headers["Warning"].startswith("110")
    assert len(librus.mock.calls) == calls and tasks

    for task in tasks:
        task()
    fresh = _get(client, "calendar", **threaded)
    assert "Warning" not in fresh.headers


# --- Child list (F9) --------------------------------------------------------------------------------


def _accounts(*logins):
    return {"accounts": [{"login": x, "studentName": f"Child {x}"} for x in logins]}


def test_a_new_child_appears_within_a_day(client, librus, frozen_time, clock):
    librus.add_all()
    url = f"{PORTAL}/api/v3/SynergiaAccounts"
    librus.mock.replace("GET", url, json=_accounts(LOGIN))
    assert set(client.get(auth("/")).get_json()["calendars"]) == {LOGIN}
    librus.mock.replace("GET", url, json=_accounts(LOGIN, LOGIN_2))

    clock.advance(DAY)
    assert set(client.get(auth("/")).get_json()["calendars"]) == {LOGIN}
    clock.advance(1)
    assert set(client.get(auth("/")).get_json()["calendars"]) == {LOGIN, LOGIN_2}


def test_a_failed_child_list_refresh_keeps_the_list_and_the_feeds_still_refresh(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client, "calendar")
    url = f"{PORTAL}/api/v3/SynergiaAccounts"
    librus.mock.replace("GET", url, body=requests.Timeout("slow"))
    clock.advance(DAY + 1)
    weeks = _calls(librus, "Timetables")
    librus.add_portal_refresh()

    response = _get(client, "calendar")

    assert response.status_code == 200 and "Warning" not in response.headers
    assert _calls(librus, "Timetables") == 2 * weeks


def test_an_empty_child_list_is_asked_for_again(client, librus, frozen_time, clock):
    librus.add_portal_login()
    librus.add_portal_token()
    url = f"{PORTAL}/api/v3/SynergiaAccounts"
    librus.mock.get(url, json={"accounts": []})
    assert client.get(auth("/")).get_json() == {"calendars": {}}
    librus.mock.replace("GET", url, json=_accounts(LOGIN))

    assert set(client.get(auth("/")).get_json()["calendars"]) == {LOGIN}


def test_reloading_the_children_keeps_their_api_tokens(client, librus, frozen_time):
    librus.add_all()
    _get(client, "calendar")
    rt = _rt(client)
    before = rt.state.children[LOGIN]

    after = load_children(rt)[LOGIN]

    assert after is not before
    assert (after.api_token, after.api_token_ts) == (
        before.api_token,
        before.api_token_ts,
    )


# --- Lookups (F4) -----------------------------------------------------------------------------------


def test_a_failed_lookup_is_retried_by_the_next_request(
    client, librus, frozen_time, clock
):
    librus.add_all()
    librus.mock.replace("GET", f"{API}/Subjects", status=500)
    without = _get(client, "events")
    librus.mock.replace(
        "GET", f"{API}/Subjects", json=fixture_json("api/subjects.json")
    )

    with_names = _get(client, "events")

    assert without.status_code == 200 and without.data != with_names.data
    assert b"Matematyka" in with_names.data


def test_a_lookup_the_school_does_not_offer_is_not_asked_for_on_every_request(
    client, librus, frozen_time, clock
):
    librus.add_all()
    librus.mock.replace("GET", f"{API}/Subjects", status=403)

    _get(client, "events")
    _get(client, "events")

    assert _calls(librus, "Subjects") == 1


# --- Token handling under concurrency (F12) ---------------------------------------------------------


def test_a_token_that_another_request_already_renewed_is_reused(
    client, librus, frozen_time
):
    librus.add_all()
    _get(client, "calendar")
    calls = len(librus.mock.calls)

    token = renew_api_token(_rt(client), LOGIN, rejected="an-older-token")

    assert token == _rt(client).state.children[LOGIN].api_token
    assert len(librus.mock.calls) == calls


def test_a_401_does_not_refresh_a_portal_token_that_was_just_replaced(
    client, librus, frozen_time
):
    librus.add_all()
    _get(client, "calendar")
    rt = _rt(client)

    def answer(request):
        if "replaced" in request.headers["Authorization"]:
            return (200, {}, "{}")
        rt.state.portal_token = "replaced"  # another request got there first
        return (401, {}, "")

    librus.mock.add_callback("GET", f"{PORTAL}/api/probe", callback=answer)

    assert portal_get(rt, "/probe") == {}
    assert not [c for c in librus.mock.calls if "refresh_token" in str(c.request.body)]
    assert TOKEN_URL  # the refresh endpoint was never needed


def test_concurrent_first_requests_log_in_once(librus, clock, frozen_time):
    from school_ical_pl.web.app import create_app

    librus.add_all()
    app = create_app(TEST_SETTINGS, clock=clock.monotonic)
    barrier = threading.Barrier(4)
    statuses = []

    def request():
        barrier.wait(5)
        statuses.append(
            app.test_client().get(auth(f"/{LOGIN}/calendar.ics")).status_code
        )

    threads = [threading.Thread(target=request) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert statuses == [200] * 4
    assert _calls(librus, "login/action") == 1
    assert _calls(librus, "Timetables") == 4


# --- /health ----------------------------------------------------------------------------------------


def test_health_shows_cache_age_and_breaker_state_without_secrets(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client, "calendar")
    clock.advance(90)

    health = client.get(auth("/health"))

    assert health.get_json() == {
        "status": "ok",
        "upstream_auth": True,
        "auth": "ok",
        "breaker": {"open": False, "failures": 0, "retry_in_seconds": 0},
        "children": {
            LOGIN: {
                "name": "Ala Testowa",
                "timetable_cached": True,
                "timetable_age_seconds": 90,
                "events_cached": False,
                "events_age_seconds": None,
                "homework_cached": False,
                "homework_age_seconds": None,
            },
            LOGIN_2: {
                "name": "Bartek Przykładowy",
                "timetable_cached": False,
                "timetable_age_seconds": None,
                "events_cached": False,
                "events_age_seconds": None,
                "homework_cached": False,
                "homework_age_seconds": None,
            },
        },
    }
    for secret in ("fake-", "test-password", "test-access-token"):
        assert secret not in health.get_data(as_text=True)


def test_health_shows_a_refused_login_and_the_open_breaker(
    client, librus, frozen_time, clock
):
    librus.add_portal_login(login_status=200)
    _get(client, "calendar")

    health = _health(client)

    assert health["auth"] == "failed"
    assert health["breaker"] == {"open": True, "failures": 1, "retry_in_seconds": 900}
    assert client.get("/health").get_json() == {"status": "ok"}


def test_the_login_post_is_never_retried(client, librus, frozen_time):
    librus.add_portal_login(login_status=503)

    assert _get(client, "calendar").status_code == 503
    assert _calls(librus, "login/action") == 1


def test_a_fresh_feed_is_served_while_another_thread_holds_the_login_lock(
    client, librus, frozen_time
):
    librus.add_all()
    _get(client, "calendar")
    rt = _rt(client)
    held, release, statuses = threading.Event(), threading.Event(), []

    def renew_slowly():
        with rt.auth_lock:
            held.set()
            release.wait(5)

    holder = threading.Thread(target=renew_slowly)
    holder.start()
    assert held.wait(5)
    request = threading.Thread(
        target=lambda: statuses.append(_get(client, "calendar").status_code)
    )
    request.start()
    request.join(2)
    served_while_locked = list(statuses)
    release.set()
    holder.join(5)
    request.join(5)

    assert served_while_locked == [200]


# --- Slow upstream and threads ----------------------------------------------------------------------


def test_slow_server_errors_on_lookups_end_the_request_inside_its_time_budget(
    client, librus, frozen_time, clock
):
    def slow_failure(request):
        clock.advance(15)  # each try hangs for as long as one GET may
        return 500, {}, "upstream error"

    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    librus.add_events()
    for name in ("Subjects", "Users", "HomeWorks/Categories"):
        librus.mock.add_callback("GET", f"{API}/{name}", callback=slow_failure)
    started = clock.monotonic()

    response = _get(client, "events")

    assert response.status_code == 200  # built without the names
    assert clock.monotonic() - started <= REQUEST_BUDGET_SECONDS + 15
    assert [_calls(librus, n) for n in ("Subjects", "Users", "Categories")] == [3, 0, 0]


def test_two_threads_with_dead_portal_tokens_send_the_password_once(
    client, librus, frozen_time, monkeypatch
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    rt = _rt(client)
    portal_auth(rt)
    loads = []

    def load_while_another_thread_logs_in(runtime):
        loads.append(1)
        if len(loads) > 1:
            return load_children(runtime)
        other = threading.Thread(target=portal_auth, args=(runtime,))
        other.start()
        other.join(5)
        raise TokenExpired("portal token refresh: HTTP 400")

    monkeypatch.setattr(
        "school_ical_pl.portal.load_children", load_while_another_thread_logs_in
    )

    assert fetch_children(rt)
    assert _calls(librus, "login/action") == 2  # the first one, then the other thread's


def test_concurrent_requests_on_a_threaded_server_fetch_each_endpoint_once(
    librus, clock, frozen_time
):
    from school_ical_pl.web.app import create_app

    librus.add_all()
    app = create_app(TEST_SETTINGS, clock=clock.monotonic)
    feeds = ["calendar", "events"] * 4
    barrier = threading.Barrier(len(feeds))
    statuses = []

    def request(feed):
        barrier.wait(5)
        response = app.test_client().get(
            auth(f"/{LOGIN}/{feed}.ics"), environ_overrides={"wsgi.multithread": True}
        )
        statuses.append(response.status_code)

    threads = [threading.Thread(target=request, args=(feed,)) for feed in feeds]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert statuses == [200] * len(feeds)
    assert _calls(librus, "login/action") == 1
    assert _calls(librus, "Timetables") == 4
    assert _counts(librus) == [1, 1, 1, 1, 1]
