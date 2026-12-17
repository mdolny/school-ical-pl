"""Feed filters and reminders (T9, AC4.1 and AC4.2): query parameters on a feed's URL."""

import dataclasses
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest
import time_machine
from conftest import FROZEN_NOW, LOGIN, TEST_SETTINGS, auth, fixture_json
from icalendar import Calendar, Event
from werkzeug.datastructures import MultiDict

from school_ical_pl.calendars import add_reminder
from school_ical_pl.filters import FeedFilter, FilterError, parse_filter
from school_ical_pl.web.app import create_app

WARSAW = ZoneInfo("Europe/Warsaw")


def _url(kind, query=""):
    return auth(f"/{LOGIN}/{kind}.ics") + (f"&{query}" if query else "")


def _events(data):
    return [c for c in Calendar.from_ical(data).walk() if c.name == "VEVENT"]


def _get(client, kind, query=""):
    with time_machine.travel(FROZEN_NOW, tick=False):
        return client.get(_url(kind, query))


def _summaries(response):
    assert response.status_code == 200
    return [str(e["SUMMARY"]) for e in _events(response.data)]


def _uids(response):
    return [str(e["UID"]) for e in _events(response.data)]


def _signed_in(librus):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()


def _ids(response):
    """The Librus ids of the events feed's entries, from their v1 UIDs."""
    assert response.status_code == 200
    return {int(uid.split("@")[0].rsplit("-", 1)[1]) for uid in _uids(response)}


# --- Parsing and normalising ----------------------------------------------------------------------


def test_no_parameters_and_the_default_values_are_the_unfiltered_feed():
    assert parse_filter(MultiDict(), "calendar") == FeedFilter()
    assert parse_filter(MultiDict({"cancelled": "hide"}), "calendar") == FeedFilter()
    assert parse_filter(MultiDict({"token": "x", "v": "2"}), "events") == FeedFilter()


def test_order_case_spaces_and_repeats_do_not_change_the_filter():
    one = parse_filter(
        MultiDict({"subjects": "Język polski,Matematyka", "types": "quiz,exam"}),
        "events",
    )
    two = parse_filter(
        MultiDict(
            {"subjects": " MATEMATYKA , język polski,matematyka", "types": "exam,quiz"}
        ),
        "events",
    )
    decomposed = parse_filter(MultiDict({"subjects": "Język polski"}), "events")

    assert one == two and hash(one) == hash(two)
    assert decomposed.subjects == frozenset({"język polski"})


@pytest.mark.parametrize(
    "kind,query",
    [
        ("events", "types=grade"),
        ("events", "types=Exam"),
        ("events", "types="),
        ("events", "types=exam,"),
        ("events", "types=exam&types=quiz"),
        ("events", "subjects="),
        ("events", "subjects=" + "a" * 65),
        ("events", "subjects=" + ",".join(f"s{n}" for n in range(21))),
        ("events", "subjects=Mate%00matyka"),
        ("events", "subjects=Matematyka,%FF"),
        ("calendar", "subjects=%FF"),
        ("events", "reminder=18:00"),
        ("events", "reminder=8d@18:00"),
        ("events", "reminder=1d@24:00"),
        ("events", "reminder=1d@18:60"),
        ("events", "reminder=١d@18:00"),
        ("events", "cancelled=show"),
        ("calendar", "cancelled=yes"),
        ("calendar", "cancelled="),
        ("calendar", "types=exam"),
        ("calendar", "reminder=1d@18:00"),
    ],
)
def test_an_invalid_filter_is_a_400_and_asks_librus_nothing(
    kind, query, client, librus, clock
):
    librus.add_all()

    response = client.get(_url(kind, query))

    assert response.status_code == 400
    assert response.get_data(as_text=True).startswith("Invalid filter: ")
    assert len(librus.mock.calls) == 0


def test_a_query_that_is_not_text_is_a_400_and_without_a_token_a_401(librus, clock):
    open_settings = dataclasses.replace(
        TEST_SETTINGS, access_token="", require_auth=False
    )
    environ = {"QUERY_STRING": "subjects=\xff\xfe"}
    open_app = create_app(open_settings, clock=clock.monotonic).test_client()
    closed_app = create_app(TEST_SETTINGS, clock=clock.monotonic).test_client()
    path = f"/{LOGIN}/events.ics"

    assert open_app.get(path, environ_overrides=environ).status_code == 400
    assert closed_app.get(path, environ_overrides=environ).status_code == 401
    assert closed_app.get(f"{path}?types=grade").status_code == 401


def test_filter_error_names_the_parameter_and_not_the_value():
    with pytest.raises(FilterError) as error:
        parse_filter(MultiDict({"cancelled": "<script>"}), "calendar")

    assert str(error.value) == "cancelled"


# --- Timetable ------------------------------------------------------------------------------------


def test_unknown_and_default_parameters_leave_the_feed_byte_for_byte(client, librus):
    librus.add_all()
    plain = _get(client, "calendar")

    for query in ("cancelled=hide", "nocache=1"):
        assert _get(client, "calendar", query).data == plain.data


def test_subjects_keeps_only_those_lessons_and_their_uids(client, librus):
    librus.add_all()
    plain = _events(_get(client, "calendar").data)

    filtered = _events(_get(client, "calendar", "subjects=matematyka").data)

    expected = [e for e in plain if str(e["SUMMARY"]).endswith("Matematyka")]
    assert expected and len(expected) < len(plain)
    assert [str(e["UID"]) for e in filtered] == [str(e["UID"]) for e in expected]


@pytest.mark.parametrize("mode,status", [("show", None), ("strike", "CANCELLED")])
def test_cancelled_lessons_can_be_shown_or_struck_through(mode, status, client, librus):
    librus.add_all()
    plain = _get(client, "calendar")

    events = _events(_get(client, "calendar", f"cancelled={mode}").data)

    cancelled = [e for e in events if str(e["SUMMARY"]).startswith("[Odwołane] ")]
    assert [str(e["SUMMARY"]) for e in cancelled] == ["[Odwołane] Biologia"]
    assert [e.get("STATUS") for e in cancelled] == [status]
    others = [str(e["UID"]) for e in events if e not in cancelled]
    assert others == _uids(plain)
    assert len({str(e["UID"]) for e in events}) == len(events)


# --- Events ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "types,ids",
    [
        ("exam", {5001, 5003}),  # 5003's category is in no list, so it is never hidden
        ("quiz", {5002, 5003}),
        ("other", {5003, 5008, 5009}),
        ("meeting", {6001, 6002}),
        ("freeday", {7001, 7004, 7005}),
        ("exam,quiz", {5001, 5002, 5003}),
    ],
)
def test_types_selects_kinds_of_events(types, ids, client, librus):
    librus.add_all()

    assert _ids(_get(client, "events", f"types={types}")) == ids


def test_subjects_applies_to_entries_with_a_subject_only(client, librus):
    librus.add_all()

    ids = _ids(_get(client, "events", "subjects=Matematyka,J%C4%99zyk+polski"))

    assert ids == {5001, 5002, 6001, 6002, 7001, 7004, 7005}


@pytest.mark.parametrize(
    "query,endpoint",
    [("subjects=Matematyka", "Subjects"), ("types=exam", "HomeWorks/Categories")],
)
def test_a_filter_that_needs_a_missing_lookup_is_a_503_not_an_emptier_calendar(
    query, endpoint, client, librus
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    # Only the failing answer is registered for this endpoint, so a retry fails too.
    lookups = {
        "Subjects": "api/subjects.json",
        "Users": "api/users.json",
        "HomeWorks/Categories": "api/hw_categories.json",
    }
    for name, fixture in lookups.items():
        if name == endpoint:
            librus.add_api(name, status=500)
        else:
            librus.add_api(name, fixture)
    librus.add_events()

    assert _get(client, "events", query).status_code == 503
    assert _get(client, "events", "types=meeting").status_code == 200
    assert _get(client, "events").status_code == 200


# --- A table that lacks an id (review of T9) -------------------------------------------------------

TABLES = {
    "Subjects": ("api/subjects.json", "Subjects"),
    "HomeWorks/Categories": ("api/hw_categories.json", "Categories"),
}


def _without(endpoint, item_id):
    """The lookup answer with one row missing, as a new subject or category would be."""
    fixture, key = TABLES[endpoint]
    return {key: [row for row in fixture_json(fixture)[key] if row["Id"] != item_id]}


def _librus_with_partial_table(librus, endpoint, item_id, later=None):
    """`endpoint` answers without `item_id` first, then with `later` (default: the same)."""
    _signed_in(librus)
    for name, fixture in (
        ("Subjects", "api/subjects.json"),
        ("Users", "api/users.json"),
        ("HomeWorks/Categories", "api/hw_categories.json"),
    ):
        if name != endpoint:
            librus.add_api(name, fixture)
    librus.add_api(endpoint, json=_without(endpoint, item_id))
    librus.add_api(endpoint, **(later or {"json": _without(endpoint, item_id)}))
    librus.add_events()


@pytest.mark.parametrize(
    "query,endpoint,item_id,expected",
    [
        ("types=exam", "HomeWorks/Categories", 301, {5001, 5003}),
        ("subjects=Matematyka", "Subjects", 101, {5001, 6001, 6002, 7001, 7004, 7005}),
    ],
)
def test_an_id_missing_from_a_table_keeps_the_event_and_says_so(
    query, endpoint, item_id, expected, client, librus, caplog
):
    _librus_with_partial_table(librus, endpoint, item_id)

    first = _get(client, "events", query)
    second = _get(client, "events", query)

    assert _ids(first) == expected
    assert second.data == first.data
    warnings = [r for r in caplog.records if "PORTAL_CHANGED" in r.getMessage()]
    assert [endpoint in r.getMessage() for r in warnings].count(True) == 1


@pytest.mark.parametrize(
    "query,endpoint,item_id,expected",
    [
        ("types=quiz", "HomeWorks/Categories", 301, {5002, 5003}),
        (
            "subjects=Biologia",
            "Subjects",
            101,
            {5008, 5009, 6001, 6002, 7001, 7004, 7005},
        ),
    ],
)
def test_a_missing_id_reloads_the_table_once_before_its_ttl(
    query, endpoint, item_id, expected, client, librus
):
    fixture, _ = TABLES[endpoint]
    _librus_with_partial_table(
        librus, endpoint, item_id, later={"json": fixture_json(fixture)}
    )

    ids = _ids(_get(client, "events", query))

    assert ids == expected
    assert librus.calls_to(endpoint) == 2


def test_an_id_that_stays_unknown_is_asked_for_only_once(client, librus):
    librus.add_all()  # 5003 has a category that no list holds

    for _ in range(3):
        assert _get(client, "events").status_code == 200

    assert librus.calls_to("HomeWorks/Categories") == 2


def test_a_failed_reload_keeps_the_names_there_are(client, librus):
    _librus_with_partial_table(librus, "Subjects", 101, later={"status": 500})

    summaries = _summaries(_get(client, "events"))

    assert any("Język polski" in summary for summary in summaries)
    assert len(summaries) == 10


def test_an_unknown_category_is_not_an_entry_type_for_meetings_only(client, librus):
    librus.add_all()

    assert _ids(_get(client, "events", "types=meeting")) == {6001, 6002}


# --- Reminders ------------------------------------------------------------------------------------


def _alarms(event):
    return [c for c in event.subcomponents if c.name == "VALARM"]


def test_there_is_no_reminder_unless_asked_for(client, librus):
    librus.add_all()

    assert b"VALARM" not in _get(client, "events").data


def test_a_reminder_rings_the_day_before_at_the_given_time(client, librus):
    librus.add_all()

    response = _get(client, "events", "types=exam,quiz&reminder=1d@18:00")

    timed, all_day, _unknown_category = _events(response.data)
    assert [a["TRIGGER"].dt for a in _alarms(timed)] == [
        datetime(2026, 3, 9, 17, 0, tzinfo=UTC)  # 18:00 in Warsaw, the day before
    ]
    assert [a["TRIGGER"].dt for a in _alarms(all_day)] == [
        datetime(2026, 3, 11, 17, 0, tzinfo=UTC)
    ]
    assert b"TRIGGER;VALUE=DATE-TIME:20260309T170000Z\r\n" in response.data
    assert _alarms(timed)[0]["ACTION"] == "DISPLAY"
    assert _alarms(timed)[0]["DESCRIPTION"] == timed["SUMMARY"]


@pytest.mark.parametrize(
    "start,days,at,ring",
    [
        # Clocks go forward at 02:00 on 2026-03-29, from UTC+1 to UTC+2.
        (datetime(2026, 3, 29, 9, 0, tzinfo=WARSAW), 1, time(18), (3, 28, 17)),
        (date(2026, 3, 29), 1, time(18), (3, 28, 17)),
        (date(2026, 3, 31), 3, time(18), (3, 28, 17)),  # days that span the change
        (date(2026, 3, 30), 0, time(7), (3, 30, 5)),
        (date(2026, 10, 26), 2, time(18), (10, 24, 16)),  # back to UTC+1 on 10-25
    ],
)
def test_the_reminder_rings_at_the_local_time_whatever_the_clocks_did(
    start, days, at, ring
):
    event = Event()
    event.add("summary", "x")
    event.add("dtstart", start)

    reminded = add_reminder(event, days, at, WARSAW)

    assert [a["TRIGGER"].dt for a in _alarms(reminded)] == [
        datetime(2026, *ring, tzinfo=UTC)
    ]


def test_a_reminder_needs_a_start():
    event = Event()
    event.add("summary", "x")

    with pytest.raises(KeyError, match="DTSTART"):
        add_reminder(event, 1, time(18), WARSAW)


# --- Caching, ETag and links ----------------------------------------------------------------------


def test_the_etag_of_a_filtered_feed_is_stable(client, librus, clock):
    librus.add_all()
    first = _get(client, "events", "types=exam,quiz&reminder=1d@18:00")
    calls = len(librus.mock.calls)

    same = _get(client, "events", "reminder=1d@18:00&types=quiz,exam")
    clock.advance(1801)  # fetched again, the same data
    later = _get(client, "events", "types=exam,quiz&reminder=1d@18:00")

    assert first.headers["ETag"] == same.headers["ETag"] == later.headers["ETag"]
    assert calls < len(librus.mock.calls)
    with time_machine.travel(FROZEN_NOW, tick=False):
        url = _url("events", "types=exam,quiz&reminder=1d@18:00")
        headers = {"If-None-Match": first.headers["ETag"]}
        assert client.get(url, headers=headers).status_code == 304


def test_filters_cause_no_extra_upstream_calls(client, librus):
    librus.add_all()
    _get(client, "events")
    _get(client, "calendar")
    calls = len(librus.mock.calls)

    _get(client, "events", "types=exam&subjects=Matematyka")
    _get(client, "calendar", "cancelled=strike&subjects=Biologia")

    assert len(librus.mock.calls) == calls


@pytest.mark.parametrize("kind", ["calendar", "events"])
def test_when_a_build_fails_only_the_copy_with_the_same_filter_is_served(
    kind, client, librus, monkeypatch
):
    librus.add_all()
    good = _get(client, kind, "subjects=Matematyka")

    def fail(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("school_ical_pl.feeds.to_ics", fail)
    again = _get(client, kind, "subjects=matematyka")
    other = _get(client, kind, "subjects=Biologia")

    assert again.status_code == 200 and again.data == good.data
    assert again.headers["Warning"].startswith("110")
    assert other.status_code == 503
    assert _get(client, kind).status_code == 503


def test_the_number_of_filtered_copies_is_bounded(client, librus):
    librus.add_all()

    for number in range(70):
        _get(client, "events", f"subjects=s{number}")

    state = client.application.extensions["school_ical_pl"].state
    assert len(state.filtered) == 64


def test_a_feed_token_opens_its_filtered_feed_and_no_other(librus, clock):
    settings = dataclasses.replace(TEST_SETTINGS, feed_tokens_mode="per-feed")
    http = create_app(settings, clock=clock.monotonic).test_client()
    librus.add_all()

    with time_machine.travel(FROZEN_NOW, tick=False):
        index = http.get(auth("/")).get_json()["calendars"][LOGIN]
        url = index["events_url"]
        assert http.get(f"{url}&types=exam").status_code == 200
        other = index["timetable_url"].split("?")[0]
        token = url.split("?")[1]
        assert http.get(f"{other}?{token}&cancelled=show").status_code == 401
