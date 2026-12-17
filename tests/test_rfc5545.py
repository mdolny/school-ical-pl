"""T6: the feeds are valid RFC 5545 (AC2.3) and carry no owner-specific domain (AC2.4).

No external validator is available offline, so the required properties are checked on the output
re-parsed with icalendar.
"""

import dataclasses
import tomllib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import responses
import time_machine
from conftest import API, FROZEN_NOW, LOGIN, PORTAL, TEST_SETTINGS, auth, fixture_json
from icalendar import Calendar

from school_ical_pl import __version__
from school_ical_pl.web.app import create_app

ROOT = Path(__file__).parent.parent
FEEDS = ("calendar", "events")
DOMAIN = TEST_SETTINGS.uid_domain


def _fetch(client, feed):
    response = client.get(auth(f"/{LOGIN}/{feed}.ics"))
    assert response.status_code == 200
    return response


def _app_client(clock, **settings):
    app = create_app(
        dataclasses.replace(TEST_SETTINGS, **settings), clock=clock.monotonic
    )
    return app.test_client()


def _events(data):
    return Calendar.from_ical(data).walk("VEVENT")


def _assert_valid(data):
    assert data.endswith(b"END:VCALENDAR\r\n")
    assert data.count(b"\n") == data.count(b"\r\n")
    assert all(len(line) <= 75 for line in data.split(b"\r\n"))
    calendar = Calendar.from_ical(data)
    assert calendar["VERSION"] == "2.0" and calendar["PRODID"]
    assert [component.errors for component in calendar.walk() if component.errors] == []
    assert calendar.get_missing_tzids() == set()
    for timezone in calendar.walk("VTIMEZONE"):
        assert timezone["TZID"]
        for rule in timezone.subcomponents:
            assert {"DTSTART", "TZOFFSETFROM", "TZOFFSETTO"} <= set(rule)
    events = calendar.walk("VEVENT")
    assert events
    for event in events:
        assert {"UID", "DTSTAMP", "DTSTART"} <= set(event)
        assert event["DTSTAMP"].dt.utcoffset() == timedelta(0)
        if "DTEND" in event:
            start, end = event["DTSTART"].dt, event["DTEND"].dt
            assert type(start) is type(end) and start < end
    uids = [str(event["UID"]) for event in events]
    assert len(uids) == len(set(uids))


@pytest.mark.parametrize("zone", ["Europe/Warsaw", "America/New_York", "UTC"])
@pytest.mark.parametrize("feed", FEEDS)
def test_a_feed_is_valid_in_any_configured_timezone(
    librus, frozen_time, clock, feed, zone
):
    librus.add_all()

    data = _fetch(_app_client(clock, tz=ZoneInfo(zone)), feed).data

    _assert_valid(data)
    assert Calendar.from_ical(data)["X-WR-TIMEZONE"] == zone
    timezones = Calendar.from_ical(data).walk("VTIMEZONE")
    assert [str(t["TZID"]) for t in timezones] == ([] if zone == "UTC" else [zone])
    if zone != "UTC":
        assert data.index(b"BEGIN:VTIMEZONE") < data.index(b"BEGIN:VEVENT")


def _fetch_later(client, clock, feed, minutes, elapsed):
    """Fetch `minutes` after FROZEN_NOW; `elapsed` is what the monotonic clock moves on."""
    clock.advance(elapsed)
    with time_machine.travel(FROZEN_NOW + timedelta(minutes=minutes), tick=False):
        return _fetch(client, feed).data


def _stamps(data):
    return {e["DTSTAMP"].dt for e in _events(data)}


@pytest.mark.parametrize("feed", FEEDS)
def test_a_feed_is_byte_identical_as_long_as_the_data_is_the_same(
    client, librus, clock, feed
):
    librus.add_all()
    first = _fetch_later(client, clock, feed, 0, 0)
    cached = _fetch_later(client, clock, feed, 10, 600)
    calls = len(librus.mock.calls)
    refetched = _fetch_later(client, clock, feed, 31, 1260)

    assert len(librus.mock.calls) > calls  # upstream really was asked again
    assert cached == refetched == first
    assert _stamps(first) == {FROZEN_NOW.astimezone(UTC)}


def test_dtstamp_moves_on_when_the_data_changes(client, librus, clock):
    librus.add_all()
    first = _fetch_later(client, clock, "events", 0, 0)
    changed = fixture_json("api/homeworks.json")
    changed["HomeWorks"][0]["Content"] = "Zmieniony temat"
    librus.mock.replace("GET", f"{API}/HomeWorks", json=changed)

    refetched = _fetch_later(client, clock, "events", 31, 1860)

    assert refetched != first
    assert _stamps(refetched) == {datetime(2026, 3, 4, 9, 31, tzinfo=UTC)}


@pytest.mark.parametrize("feed", FEEDS)
def test_the_uid_domain_is_the_configured_one_and_the_prodid_has_none(
    librus, frozen_time, clock, feed
):
    librus.add_all()

    data = _fetch(_app_client(clock, uid_domain="family.example"), feed).data

    assert all(str(e["UID"]).endswith("@family.example") for e in _events(data))
    assert Calendar.from_ical(data)["PRODID"] == f"-//school-ical-pl//{__version__}//EN"
    assert DOMAIN.encode() not in data


def test_the_version_in_the_prodid_is_the_project_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert __version__ == project["project"]["version"]


@pytest.mark.parametrize("feed", FEEDS)
def test_the_content_type_names_the_charset_once(
    client, librus, frozen_time, clock, feed
):
    librus.add_all()
    fresh = _fetch(client, feed)
    clock.advance(1801)
    librus.mock.reset()  # every refresh fails now
    stale = _fetch(client, feed)

    assert "Warning" in stale.headers
    for response in (fresh, stale):
        assert response.headers["Content-Type"] == "text/calendar; charset=utf-8"


# --- Parallel lessons (F7) --------------------------------------------------------------------------


def _lesson(number, subject, teacher, **extra):
    return {
        "LessonNo": number,
        "HourFrom": "08:00",
        "HourTo": "08:45",
        "IsCanceled": False,
        "Subject": subject,
        "Teacher": teacher,
        **extra,
    }


def _uids(client, librus, *slots):
    """The UIDs of a feed whose only lessons are `slots`, on 2026-03-04."""
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    week = fixture_json("api/timetable_2026-03-02.json")
    week["Timetable"] = {"2026-03-04": list(slots)}
    librus.mock.get(f"{API}/Timetables", json=week)  # every week answers the same day
    with time_machine.travel(FROZEN_NOW, tick=False):
        events = _events(_fetch(client, "calendar").data)
    return sorted({str(e["UID"]) for e in events})


def _uid(tail):
    return f"librus-{LOGIN}-2026-03-04-{tail}@{DOMAIN}"


def _app_without_repeats(clock):
    return _app_client(clock, weeks_ahead=1)


def test_only_lessons_that_share_a_slot_get_a_new_uid(librus, clock):
    english = {"Id": "11", "Name": "Angielski"}
    jan = {"Id": "21", "FirstName": "Jan", "LastName": "A"}
    ewa = {"Id": "22", "FirstName": "Ewa", "LastName": "B"}

    uids = _uids(
        _app_without_repeats(clock),
        librus,
        [_lesson(1, english, jan)],
        [_lesson(3, english, jan), _lesson(3, english, ewa)],  # two groups
    )

    assert uids == [_uid("1"), _uid("3-11-21"), _uid("3-11-22")]


def test_a_slot_whose_other_lesson_is_cancelled_keeps_the_old_uid(librus, clock):
    maths = {"Id": "12", "Name": "Matematyka"}
    jan = {"Id": "21", "FirstName": "Jan", "LastName": "A"}

    uids = _uids(
        _app_without_repeats(clock),
        librus,
        [
            _lesson(2, maths, jan, IsCanceled=True),
            _lesson(2, maths, jan, IsSubstitutionClass=True),
        ],
    )

    assert uids == [_uid("2")]


def test_without_ids_the_names_keep_parallel_lessons_apart_in_any_order(librus, clock):
    english, german = {"Name": "Angielski"}, {"Name": "Niemiecki"}
    jan = {"FirstName": "Jan", "LastName": "A"}
    pair = [_lesson(3, english, jan), _lesson(3, german, jan)]

    uids = _uids(_app_without_repeats(clock), librus, pair)

    assert len(uids) == 2
    assert all(u.startswith(f"librus-{LOGIN}-2026-03-04-3-") for u in uids)
    assert not any(name in u for u in uids for name in ("Angielski", "Jan"))
    librus.mock.reset()
    assert _uids(_app_without_repeats(clock), librus, pair[::-1]) == uids


def test_identical_parallel_entries_are_still_unique(librus, clock):
    maths = {"Id": "12", "Name": "Matematyka"}
    jan = {"Id": "21", "FirstName": "Jan", "LastName": "A"}

    uids = _uids(
        _app_without_repeats(clock),
        librus,
        [_lesson(4, maths, jan), _lesson(4, maths, jan)],
    )

    assert set(uids) == {_uid("4-12-21"), _uid("4-12-21-2")}


def test_the_free_day_event_is_all_day(client, librus, frozen_time, clock):
    librus.add_all()

    events = _events(_fetch(client, "events").data)

    assert any(type(e["DTSTART"].dt) is date for e in events)


@time_machine.travel(FROZEN_NOW, tick=False)
@pytest.mark.parametrize("feed", FEEDS)
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_special_characters_in_the_childs_name_are_escaped(
    client, librus, feed, newline
):
    librus.add_all()
    accounts = fixture_json("portal/accounts.json")["accounts"]
    named = {**accounts[0], "studentName": f"Ala, T; \\ x{newline}Y"}
    librus.mock.replace(
        responses.GET,
        f"{PORTAL}/api/v3/SynergiaAccounts",
        json={"accounts": [named, *accounts[1:]]},
    )

    text = _fetch(client, feed).data.replace(b"\r\n ", b"")  # unfold the long lines

    names = [
        line
        for line in text.split(b"\r\n")
        if line.startswith((b"NAME:", b"X-WR-CALNAME:"))
    ]
    assert len(names) == 2
    for line in names:
        assert line.endswith(rb" - Ala\, T\; \\ x\nY")
