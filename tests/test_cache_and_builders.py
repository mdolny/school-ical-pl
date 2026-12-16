"""Caching, token ageing, lookups and the per-feed filtering rules, as they behave today."""

from conftest import LOGIN, TEST_ACCESS_TOKEN, auth, load_app_copy
from icalendar import Calendar

TTL = 1800  # CACHE_TTL_SECONDS default
API_TOKEN_AGE = 5 * 3600
LOOKUP_AGE = 4 * 3600


def _events(data: bytes):
    return [c for c in Calendar.from_ical(data).walk() if c.name == "VEVENT"]


def _get(client, feed):
    return client.get(auth(f"/{LOGIN}/{feed}.ics"))


# --- Cache -----------------------------------------------------------------------------------------


def test_a_second_request_inside_the_ttl_is_served_from_the_cache(
    client, librus, frozen_time, clock
):
    librus.add_all()
    first = _get(client, "calendar")
    calls = len(librus.mock.calls)

    clock.advance(
        TTL
    )  # exactly the TTL is still fresh: the rule is "older than", not "at least"
    second = _get(client, "calendar")

    assert second.data == first.data
    assert len(librus.mock.calls) == calls


def test_a_request_after_the_ttl_rebuilds_but_reuses_the_logins_and_tokens(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client, "calendar")
    timetable_calls = librus.calls_to("Timetables")

    clock.advance(TTL + 1)
    _get(client, "calendar")

    assert librus.calls_to("Timetables") == 2 * timetable_calls
    assert librus.calls_to("login/action") == 1
    assert librus.calls_to("SynergiaAccounts/fresh") == 1


def test_the_two_feeds_have_independent_caches(client, librus, frozen_time, clock):
    librus.add_all()
    _get(client, "calendar")
    assert librus.calls_to("HomeWorks") == 0

    _get(client, "events")

    # HomeWorks, its categories, and a second look for the one category that list lacks.
    assert librus.calls_to("HomeWorks") == 3
    assert librus.calls_to("Timetables") == 4  # the timetable was not fetched again


def test_a_custom_ttl_applies(monkeypatch, librus, frozen_time, clock):
    module = load_app_copy(
        monkeypatch,
        clock,
        ACCESS_TOKEN=TEST_ACCESS_TOKEN,
        CACHE_TTL_SECONDS="3600",
        FEED_TOKENS_MODE="shared",
        LIBRUS_EMAIL="parent@example.invalid",
        LIBRUS_PASS="x",
    )
    librus.add_all()
    http = module.app.test_client()

    http.get(auth(f"/{LOGIN}/calendar.ics"))
    clock.advance(TTL + 1)
    http.get(auth(f"/{LOGIN}/calendar.ics"))
    assert librus.calls_to("Timetables") == 4  # still fresh for the longer TTL
    clock.advance(TTL)
    http.get(auth(f"/{LOGIN}/calendar.ics"))

    assert librus.calls_to("Timetables") == 8


def test_weeks_ahead_limits_the_timetable_requests(
    monkeypatch, librus, frozen_time, clock
):
    module = load_app_copy(
        monkeypatch,
        clock,
        ACCESS_TOKEN=TEST_ACCESS_TOKEN,
        WEEKS_AHEAD="2",
        FEED_TOKENS_MODE="shared",
        LIBRUS_EMAIL="parent@example.invalid",
        LIBRUS_PASS="x",
    )
    librus.add_all()

    module.app.test_client().get(auth(f"/{LOGIN}/calendar.ics"))

    assert librus.calls_to("Timetables") == 2


def test_uid_domain_is_configurable_and_lands_in_every_uid_but_not_the_prodid(
    monkeypatch, librus, frozen_time, clock
):
    module = load_app_copy(
        monkeypatch,
        clock,
        ACCESS_TOKEN=TEST_ACCESS_TOKEN,
        UID_DOMAIN="cal.example.test",
        FEED_TOKENS_MODE="shared",
        LIBRUS_EMAIL="parent@example.invalid",
        LIBRUS_PASS="x",
    )
    librus.add_all()
    http = module.app.test_client()

    for feed in ("calendar", "events"):
        calendar = Calendar.from_ical(http.get(auth(f"/{LOGIN}/{feed}.ics")).data)
        assert "cal.example.test" not in str(calendar["PRODID"])
        assert all(
            str(e["UID"]).endswith("@cal.example.test")
            for e in _events(calendar.to_ical())
        )


# --- API token and lookups ageing --------------------------------------------------------------------


def test_the_api_token_is_refreshed_once_it_is_older_than_five_hours(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client, "calendar")

    clock.advance(API_TOKEN_AGE + 1)  # the feed cache has expired too, so this rebuilds
    _get(client, "calendar")

    assert librus.calls_to("SynergiaAccounts/fresh") == 2


def test_the_api_token_is_kept_until_it_is_older_than_five_hours(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client, "calendar")
    clock.advance(API_TOKEN_AGE)
    _get(client, "events")  # build with a token that is exactly 5 h old

    assert librus.calls_to("SynergiaAccounts/fresh") == 1


def test_lookups_are_loaded_once_and_refreshed_after_four_hours(
    client, librus, frozen_time, clock
):
    librus.add_all()
    _get(client, "events")
    clock.advance(TTL + 1)
    _get(client, "events")
    assert librus.calls_to("/Subjects") == 1

    clock.advance(LOOKUP_AGE)
    _get(client, "events")
    assert librus.calls_to("/Subjects") == 2


def test_a_failed_lookup_leaves_events_without_that_name_and_is_tried_again(
    client, librus, frozen_time, clock
):
    # F4: a failure is not remembered as a loaded table.
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    librus.add_api("Subjects", status=500)
    librus.add_api("Users", "api/users.json")
    librus.add_api("HomeWorks/Categories", "api/hw_categories.json")
    librus.add_events()

    summaries = [str(e["SUMMARY"]) for e in _events(_get(client, "events").data)]
    assert summaries[0] == "[Sprawdzian] - Ułamki zwykłe"  # no subject name

    _get(client, "events")
    assert librus.calls_to("/Subjects") == 6  # three tries in each of the two requests


def test_a_failed_optional_part_of_the_events_feed_is_left_out_and_the_rest_is_kept(
    client, librus, frozen_time, clock
):
    """Conferences and free days are optional (T4): an account without them still gets the exams."""
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    librus.add_lookups()
    librus.add_api("HomeWorks", "api/homeworks.json")
    librus.add_api("ParentTeacherConferences", status=404)
    librus.add_api("SchoolFreeDays", status=403)

    response = _get(client, "events")

    kinds = {str(e["UID"]).split("-")[1] for e in _events(response.data)}
    assert response.status_code == 200
    assert kinds == {"event"}  # exams only: no ptc, no freeday


def test_a_failed_week_fails_the_build_and_nothing_is_cached(
    client, librus, frozen_time, clock
):
    """A timetable with a hole is worse than the last good one (T4); see test_reliability.py."""
    from conftest import API, WEEK_STARTS, fixture_json
    from responses import matchers

    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    for week in WEEK_STARTS:
        kwargs = (
            {"status": 500}
            if week == "2026-03-09"
            else {"json": fixture_json(f"api/timetable_{week}.json")}
        )
        librus.mock.get(
            f"{API}/Timetables",
            match=[matchers.query_param_matcher({"weekStart": week})],
            **kwargs,
        )

    response = client.get(auth(f"/{LOGIN}/calendar.ics"))

    assert response.status_code == 503
    assert (
        client.application.extensions["school_ical_pl"].state.caches[LOGIN].ics is None
    )


# --- Builder rules (what the golden files show, one rule at a time) -----------------------------------


def test_timetable_skips_cancelled_lessons_and_lessons_without_hours(
    client, librus, frozen_time, clock
):
    librus.add_all()

    summaries = [str(e["SUMMARY"]) for e in _events(_get(client, "calendar").data)]

    assert "Brak godziny" not in summaries  # HourFrom is empty
    assert (
        summaries.count("Biologia") == 1
    )  # the cancelled Monday lesson is gone; Tuesday's is a substitution
    assert "[Zastępstwo] Biologia" in summaries


def test_timetable_uses_a_question_mark_for_a_missing_subject_and_omits_an_empty_teacher(
    client, librus, frozen_time, clock
):
    librus.add_all()

    event = next(
        e for e in _events(_get(client, "calendar").data) if str(e["SUMMARY"]) == "?"
    )

    assert "DESCRIPTION" not in event


def test_events_window_runs_from_two_weeks_back_to_weeks_ahead_inclusive(
    client, librus, frozen_time, clock
):
    librus.add_all()

    ids = [str(e["UID"]).split("@")[0] for e in _events(_get(client, "events").data)]

    assert "librus-event-7000101-5008" in ids  # exactly today - 2 weeks
    assert "librus-event-7000101-5009" in ids  # exactly today + 4 weeks
    for left_out in ("5004", "5005", "5006", "5007", "5010"):
        assert f"librus-event-7000101-{left_out}" not in ids
    assert "librus-ptc-7000101-6003" not in ids
    assert (
        "librus-freeday-7000101-7002" not in ids
        and "librus-freeday-7000101-7003" not in ids
    )
    assert "librus-freeday-7000101-7004" in ids  # overlaps the window start


def test_exam_with_a_time_is_45_minutes_a_conference_one_hour_and_an_exam_without_time_is_all_day(
    client, librus, frozen_time, clock
):
    librus.add_all()
    by_uid = {
        str(e["UID"]).split("@")[0]: e for e in _events(_get(client, "events").data)
    }

    exam = by_uid["librus-event-7000101-5001"]
    assert (exam["DTEND"].dt - exam["DTSTART"].dt).total_seconds() == 45 * 60
    meeting = by_uid["librus-ptc-7000101-6001"]
    assert (meeting["DTEND"].dt - meeting["DTSTART"].dt).total_seconds() == 3600
    all_day = by_uid["librus-event-7000101-5002"]
    assert "DTEND" not in all_day and str(all_day["DTSTART"].dt) == "2026-03-12"
    assert (
        "DTEND" not in by_uid["librus-event-7000101-5003"]
    )  # unparsable TimeFrom falls back to all-day
    assert "DTEND" not in by_uid["librus-ptc-7000101-6002"]  # 00:00:00 means "no time"


def test_free_days_are_all_day_with_an_exclusive_end(
    client, librus, frozen_time, clock
):
    librus.add_all()
    by_uid = {
        str(e["UID"]).split("@")[0]: e for e in _events(_get(client, "events").data)
    }

    holiday = by_uid["librus-freeday-7000101-7001"]
    assert (str(holiday["DTSTART"].dt), str(holiday["DTEND"].dt)) == (
        "2026-03-25",
        "2026-03-28",
    )
    single = by_uid["librus-freeday-7000101-7005"]
    assert (str(single["DTSTART"].dt), str(single["DTEND"].dt)) == (
        "2026-03-30",
        "2026-03-31",
    )
    assert (
        str(single["SUMMARY"]) == "[Wolne] Dzień wolny"
    )  # name missing: the default is used
