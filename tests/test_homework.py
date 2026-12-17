"""The homework feed (T10, AC5.1 and AC5.2): assignments on their due date."""

import dataclasses
from datetime import UTC, date, datetime, timedelta

import pytest
import requests
import time_machine
from conftest import API, FROZEN_NOW, LOGIN, TEST_SETTINGS, auth
from icalendar import Calendar

from school_ical_pl.links import feed_id
from school_ical_pl.models import Window
from school_ical_pl.parse import parse_homework
from school_ical_pl.web.app import create_app

ENDPOINT = "HomeWorkAssignments"
FID = feed_id(TEST_SETTINGS, LOGIN)
ANY_DATE = Window(date.min, date.max)


def _url(query="", kind="homework"):
    return auth(f"/feeds/{FID}/{kind}.ics") + (f"&{query}" if query else "")


def _get(client, query="", kind="homework", now=FROZEN_NOW):
    with time_machine.travel(now, tick=False):
        return client.get(_url(query, kind))


def _events(response):
    assert response.status_code == 200
    return [c for c in Calendar.from_ical(response.data).walk() if c.name == "VEVENT"]


def _summaries(response):
    return [str(e["SUMMARY"]) for e in _events(response)]


def _signed_in(librus):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()


def _state(client):
    return client.application.extensions["school_ical_pl"].state


# --- Assignments ----------------------------------------------------------------------------------


def test_assignments_are_all_day_events_on_their_due_date(client, librus):
    librus.add_all()

    events = {str(e["SUMMARY"]): e for e in _events(_get(client))}

    # 9004 is due outside the window, 9005 has no due date.
    assert set(events) == {
        "[Zadanie] Matematyka - Zadania ze strony 42",
        "[Zadanie] Plakat o lesie",
        "[Zadanie] Język polski - Notatka z lektury",
    }
    maths = events["[Zadanie] Matematyka - Zadania ze strony 42"]
    assert maths["DTSTART"].dt == date(2026, 3, 9)
    assert str(maths["DESCRIPTION"]) == (
        "Rozwiąż zadania od pierwszego do czwartego.\nNauczyciel: Zofia Wzorcowa"
    )
    polish = events["[Zadanie] Język polski - Notatka z lektury"]
    assert str(polish["DESCRIPTION"]) == "Nauczyciel: Jan Przykładowy"


@pytest.mark.parametrize(
    "item,summary",
    [
        ({"Id": 1, "DueDate": "2026-03-05"}, "[Zadanie]"),
        ({"Id": 1, "DueDate": "2026-03-05", "Topic": "  "}, "[Zadanie]"),
        (
            {"Id": 1, "DueDate": "2026-03-05", "Subject": None, "Teacher": None},
            "[Zadanie]",
        ),
        ({"Id": 1, "DueDate": "2026-03-05", "Topic": 7}, "[Zadanie] 7"),
    ],
)
def test_missing_or_odd_fields_do_not_break_the_feed(item, summary, client, librus):
    _signed_in(librus)
    librus.add_lookups()
    librus.add_api(ENDPOINT, json={ENDPOINT: [item]})

    assert _summaries(_get(client)) == [summary]


@pytest.mark.parametrize("due", [None, "", "soon", 20260305])
def test_an_assignment_without_a_usable_due_date_is_left_out(due, client, librus):
    _signed_in(librus)
    librus.add_lookups()
    good = {"Id": 2, "DueDate": "2026-03-09", "Topic": "T"}
    librus.add_api(ENDPOINT, json={ENDPOINT: [{"Id": 1, "DueDate": due}, good]})

    assert _summaries(_get(client)) == ["[Zadanie] T"]


def test_no_assignments_is_an_empty_calendar_without_a_notice(client, librus):
    _signed_in(librus)
    librus.add_lookups()
    librus.add_api(ENDPOINT, json={ENDPOINT: []})

    assert _events(_get(client)) == []


def test_the_list_is_cached_and_shared_by_filtered_feeds(client, librus):
    librus.add_all()

    for query in ("", "", "subjects=Matematyka", "reminder=1d@18:00"):
        assert _get(client, query).status_code == 200

    assert librus.calls_to(ENDPOINT) == 1
    assert librus.calls_to("HomeWorks/Categories") == 0
    assert librus.calls_to("/Lessons") == 1


# --- Unavailable (403, 404) -----------------------------------------------------------------------


@pytest.mark.parametrize("status", [403, 404])
def test_without_the_feature_the_feed_holds_one_notice_for_today(
    status, client, librus, caplog
):
    _signed_in(librus)
    librus.add_api(ENDPOINT, status=status)

    first = _get(client)
    second = _get(client)

    (notice,) = _events(first)
    assert str(notice["SUMMARY"]) == "[Zadania] Zadania domowe są niedostępne"
    assert notice["DTSTART"].dt == date(2026, 3, 4)
    assert "Librus" in str(notice["DESCRIPTION"])
    assert second.data == first.data
    assert librus.calls_to(ENDPOINT) == 1
    assert librus.calls_to("Subjects") == 0
    assert caplog.text.count(f"{ENDPOINT} is not available") == 1


def test_the_notice_moves_to_today_and_keeps_its_uid(client, librus):
    _signed_in(librus)
    librus.add_api(ENDPOINT, status=403)

    (today,) = _events(_get(client))
    (later,) = _events(_get(client, now=FROZEN_NOW + timedelta(days=3)))

    assert later["DTSTART"].dt == date(2026, 3, 7)
    assert later["UID"] == today["UID"]


def test_the_notice_ignores_filters_and_reminders(client, librus):
    _signed_in(librus)
    librus.add_api(ENDPOINT, status=403)

    (notice,) = _events(_get(client, "subjects=Matematyka&reminder=1d@18:00"))

    assert notice.subcomponents == []


def test_the_other_feeds_keep_working_without_the_feature(client, librus):
    librus.add_api(ENDPOINT, status=403)
    librus.add_all()

    assert _summaries(_get(client)) == ["[Zadania] Zadania domowe są niedostępne"]
    assert _events(_get(client, kind="calendar"))
    assert _events(_get(client, kind="events"))


# --- Failures -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer", [{"status": 500}, {"json": {"Status": "Disabled"}}, {"body": "<html>"}]
)
def test_a_failing_endpoint_is_a_503_and_never_an_empty_feed(answer, client, librus):
    _signed_in(librus)
    librus.add_lookups()
    librus.add_api(ENDPOINT, **answer)

    assert _get(client).status_code == 503


def test_a_failure_after_a_good_answer_serves_the_old_data(client, librus, clock):
    librus.add_all()
    good = _get(client)
    librus.mock.replace("GET", f"{API}/{ENDPOINT}", status=500)
    clock.now += TEST_SETTINGS.cache_ttl + 1

    stale = _get(client)

    assert stale.data == good.data
    assert stale.headers["Warning"].startswith("110")


# --- Filters and reminders ------------------------------------------------------------------------


def test_subjects_keeps_assignments_whose_subject_is_unknown(client, librus):
    librus.add_all()

    assert set(_summaries(_get(client, "subjects=matematyka"))) == {
        "[Zadanie] Matematyka - Zadania ze strony 42",
        "[Zadanie] Plakat o lesie",
    }


def test_subjects_without_subject_names_is_a_503_not_an_emptier_calendar(
    client, librus
):
    _signed_in(librus)
    librus.add_api("Subjects", status=500)
    librus.add_api("Users", "api/users.json")
    item = {"Id": 1, "DueDate": "2026-03-09", "Subject": {"Id": 101}}
    librus.add_api(ENDPOINT, json={ENDPOINT: [item]})

    assert _get(client, "subjects=Matematyka").status_code == 503
    assert len(_events(_get(client))) == 1


def test_a_reminder_rings_before_the_due_date(client, librus):
    librus.add_all()

    events = _events(_get(client, "reminder=1d@18:00"))

    triggers = [alarm["TRIGGER"].dt for e in events for alarm in e.subcomponents]
    # 18:00 in Warsaw the day before each due date: the 9th, 11th and 6th.
    assert triggers == [datetime(2026, 3, day, 17, tzinfo=UTC) for day in (8, 10, 5)]


@pytest.mark.parametrize(
    "query", ["types=exam", "cancelled=show", "subjects=", "subjects=%FF"]
)
def test_parameters_the_feed_does_not_take_are_a_400(query, client, librus):
    response = _get(client, query)

    assert response.status_code == 400
    assert len(librus.mock.calls) == 0


# --- Links, tokens, health ------------------------------------------------------------------------


def test_the_index_lists_the_homework_feed_under_its_own_token(librus, clock):
    settings = dataclasses.replace(TEST_SETTINGS, feed_tokens_mode="per-feed")
    http = create_app(settings, clock=clock.monotonic).test_client()
    librus.add_all()

    with time_machine.travel(FROZEN_NOW, tick=False):
        entry = http.get(auth("/")).get_json()["calendars"][LOGIN]
        path, token = entry["homework_url"].split("?")
        assert path == f"/feeds/{FID}/homework.ics"
        assert http.get(entry["homework_url"]).status_code == 200
        assert (
            http.get(f"{path}?{entry['events_url'].split('?')[1]}").status_code == 401
        )
        other = entry["events_url"].split("?")[0]
        assert http.get(f"{other}?{token}").status_code == 401


def test_a_homework_link_can_be_revoked_on_its_own(librus, clock):
    settings = dataclasses.replace(
        TEST_SETTINGS,
        feed_tokens_mode="per-feed",
        token_revisions={f"{FID}/homework": 1},
    )
    before = dataclasses.replace(settings, token_revisions={})
    old, new = (
        create_app(s, clock=clock.monotonic).test_client() for s in (before, settings)
    )
    librus.add_all()

    with time_machine.travel(FROZEN_NOW, tick=False):
        url = old.get(auth("/")).get_json()["calendars"][LOGIN]["homework_url"]
        assert new.get(url).status_code == 401


def test_the_revision_setting_accepts_a_homework_feed():
    from school_ical_pl.config import Settings

    settings = Settings.from_env(
        {
            "LIBRUS_EMAIL": "parent@example.invalid",
            "LIBRUS_PASS": "test-password",
            "ACCESS_TOKEN": TEST_SETTINGS.access_token,
            "FEED_TOKEN_REVISIONS": f"{FID}/homework=2",
        }
    )

    assert settings.token_revisions == {f"{FID}/homework": 2}


def test_there_is_no_address_with_the_login_for_the_new_feed(client, librus):
    librus.add_all()

    assert client.get(auth(f"/{LOGIN}/homework.ics")).status_code == 404


def test_health_reports_the_homework_feed(client, librus):
    librus.add_all()
    _get(client)

    child = client.get(auth("/health")).get_json()["children"][LOGIN]

    assert child["homework_cached"] is True
    assert child["homework_age_seconds"] == 0
    assert _state(client).homework_caches[LOGIN].ics


def test_a_new_subject_is_looked_up_again_and_never_hides_homework(client, librus):
    _signed_in(librus)
    librus.add_api("Users", "api/users.json")
    some = {"Subjects": [{"Id": 102, "Name": "Język polski"}]}
    librus.add_api("Subjects", json=some)
    librus.add_api("Subjects", json=some)
    librus.add_homework()

    summaries = _summaries(_get(client, "subjects=Biologia"))

    assert set(summaries) == {
        "[Zadanie] Zadania ze strony 42",
        "[Zadanie] Plakat o lesie",
    }
    assert librus.calls_to("Subjects") == 2


# --- What the unseen API might send (review fixes) ------------------------------------------------


def _answer(librus, *items):
    _signed_in(librus)
    librus.add_api(ENDPOINT, json={ENDPOINT: list(items)})
    librus.add_lookups()


@pytest.mark.parametrize("due", ["2026-03-09", "2026-03-09 10:00:00"])
def test_a_due_date_may_carry_a_time(due, client, librus):
    _answer(librus, {"Id": 1, "DueDate": due, "Topic": "T"})

    (event,) = _events(_get(client))

    assert event["DTSTART"].dt == date(2026, 3, 9)


@pytest.mark.parametrize(
    "item",
    [
        {"Id": 1, "Date": "2026-03-09", "Topic": "secret topic"},
        {"Id": 1, "DueDate": "09.03.2026", "Topic": "secret topic"},
        {"Id": 1, "DueDate": None, "Topic": "secret topic"},
    ],
)
def test_a_list_without_one_usable_due_date_is_a_503(item, client, librus, caplog):
    _answer(librus, item)

    assert _get(client).status_code == 503
    assert "PORTAL_CHANGED" in caplog.text
    assert "1 of 1 item(s)" in caplog.text
    assert "secret topic" not in caplog.text


def test_an_unusable_list_leaves_the_last_good_feed(client, librus, clock):
    _answer(librus, {"Id": 1, "DueDate": "2026-03-09", "Topic": "T"})
    good = _get(client).data
    librus.mock.remove("GET", f"{API}/{ENDPOINT}")
    librus.add_api(ENDPOINT, json={ENDPOINT: [{"Id": 1, "Due": "2026-03-09"}]})
    clock.advance(3600)

    response = _get(client)

    assert (response.status_code, response.data) == (200, good)
    assert "Warning" in response.headers


def test_skipped_items_are_counted_in_the_log(client, librus, caplog):
    _answer(
        librus,
        {"Id": 1, "DueDate": "2026-03-09", "Topic": "T"},
        {"Id": 2, "Topic": "secret topic"},
    )

    assert _summaries(_get(client)) == ["[Zadanie] T"]
    assert "1 of 2 item(s)" in caplog.text
    assert "secret topic" not in caplog.text


def test_items_outside_the_window_are_no_fault(client, librus, caplog):
    _answer(librus, {"Id": 1, "DueDate": "2025-09-01", "Topic": "old"})

    assert _events(_get(client)) == []
    assert "PORTAL_CHANGED" not in caplog.text


def test_items_without_an_id_get_their_own_stable_uids(client, librus):
    items = [
        {"DueDate": "2026-03-09", "Topic": "A"},
        {"DueDate": "2026-03-09", "Topic": "B"},
        {"DueDate": "2026-03-09", "Topic": "B"},  # nothing tells these two apart
    ]
    _answer(librus, *items)

    uids = [str(e["UID"]) for e in _events(_get(client))]

    assert len(set(uids)) == 3
    assert not any(uid.startswith(f"librus-homework-{LOGIN}-0@") for uid in uids)
    fresh = create_app(TEST_SETTINGS).test_client()
    assert [str(e["UID"]) for e in _events(_get(fresh))] == uids


def test_line_breaks_in_homework_text_become_newlines(client, librus):
    _answer(
        librus,
        {"Id": 1, "DueDate": "2026-03-09", "Topic": "A\rB", "Text": "c\r\nd\re"},
    )

    response = _get(client)

    (event,) = _events(response)
    assert str(event["SUMMARY"]) == "[Zadanie] A\nB"
    assert str(event["DESCRIPTION"]) == "c\nd\ne"
    assert b"\r" not in response.data.replace(b"\r\n", b"")


def test_line_breaks_in_events_text_become_newlines(client, librus):
    _signed_in(librus)
    librus.add_api(
        "HomeWorks",
        json={"HomeWorks": [{"Id": 1, "Date": "2026-03-10", "Content": "a\rb\r\nc"}]},
    )
    librus.add_api(
        "ParentTeacherConferences",
        json={
            "ParentTeacherConferences": [
                {"Id": 2, "Date": "2026-03-11", "Topic": "d\re"}
            ]
        },
    )
    librus.add_api(
        "SchoolFreeDays",
        json={"SchoolFreeDays": [{"Id": 3, "DateFrom": "2026-03-12", "Name": "f\rg"}]},
    )
    librus.add_lookups()

    response = _get(client, kind="events")

    assert _summaries(response) == [
        "[Wydarzenie] - a\nb\nc",
        "[Zebranie] d\ne",
        "[Wolne] f\ng",
    ]
    assert b"\r" not in response.data.replace(b"\r\n", b"")


@pytest.mark.parametrize("ref", ["Subject", "Teacher", "Lesson"])
def test_id_less_items_keep_their_uid_when_the_api_reorders_them(ref):
    items = [
        {"DueDate": "2026-03-09", "Topic": "A", ref: {"Id": 1}},
        {"DueDate": "2026-03-09", "Topic": "A", ref: {"Id": 2}},
    ]
    first = {
        x.lesson_id or x.subject_id or x.teacher_id: x.id
        for x in parse_homework(items, ANY_DATE)
    }

    again = parse_homework(items[::-1], ANY_DATE)

    assert {x.lesson_id or x.subject_id or x.teacher_id: x.id for x in again} == first
    assert len(set(first.values())) == 2


@pytest.mark.parametrize("kind", ["homework", "events", "calendar"])
def test_a_lone_cr_in_a_name_does_not_break_the_feed(kind, client, librus):
    _signed_in(librus)
    librus.add_api("Subjects", json={"Subjects": [{"Id": 1, "Name": "Ma\rtematyka"}]})
    librus.add_api(
        "Users", json={"Users": [{"Id": 2, "FirstName": "Ewa\r", "LastName": "X"}]}
    )
    librus.add_api(
        "HomeWorks/Categories", json={"Categories": [{"Id": 3, "Name": "Praca\rx"}]}
    )
    item = {"Id": 1, "DueDate": "2026-03-09", "Subject": {"Id": 1}}
    librus.add_api(ENDPOINT, json={ENDPOINT: [item | {"Teacher": {"Id": 2}}]})
    exam = {"Id": 4, "Date": "2026-03-10", "Subject": {"Id": 1}, "Category": {"Id": 3}}
    librus.add_api("HomeWorks", json={"HomeWorks": [exam | {"CreatedBy": {"Id": 2}}]})
    librus.add_api("ParentTeacherConferences", json={"ParentTeacherConferences": []})
    librus.add_api("SchoolFreeDays", json={"SchoolFreeDays": []})
    lesson = {
        "HourFrom": "08:00",
        "HourTo": "08:45",
        "Subject": {"Id": 1, "Name": "Ma\rtematyka"},
        "Teacher": {"FirstName": "Ewa\r", "LastName": "X"},
    }
    librus.mock.get(f"{API}/Timetables", json={"Timetable": {"2026-03-09": [[lesson]]}})

    response = _get(client, kind=kind)

    assert any("Ma\ntematyka" in s for s in _summaries(response))
    assert b"\r" not in response.data.replace(b"\r\n", b"")


# --- The subject through the lesson (AC5.1) ------------------------------------------------------

NOTE = {"Id": 1, "DueDate": "2026-03-09", "Topic": "T", "Lesson": {"Id": 301}}


def _lessons(*pairs):
    return {"Lessons": [{"Id": i, "Subject": {"Id": s}} for i, s in pairs]}


def _with_note(librus, item=NOTE, **lessons):
    _signed_in(librus)
    librus.add_api(ENDPOINT, json={ENDPOINT: [item]})
    if lessons:
        librus.add_api("Lessons", **lessons)


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 403},
        {"status": 404},
        {"status": 500},
        {"body": requests.ConnectionError("down")},
        {"body": "<html>"},
        {"json": {}},
        {"json": {"Lessons": None}},
        {
            "json": {
                "Lessons": ["odd", {"Id": 301}, {"Id": [1], "Subject": {"Id": 101}}]
            }
        },
        {"json": _lessons((999, 101))},
    ],
)
def test_homework_stays_without_a_subject_when_the_lesson_does_not_give_one(
    answer, client, librus, caplog
):
    librus.add_lookups()
    _with_note(librus, **answer)

    assert _summaries(_get(client)) == ["[Zadanie] T"]
    assert "1 assignment(s)" in caplog.text
    assert "the Lessons lookup did not give one" in caplog.text
    assert "the Subjects lookup did not give one" not in caplog.text
    assert "PORTAL_CHANGED Lessons" not in caplog.text


@pytest.mark.parametrize(
    "subjects",
    [
        {"status": 403},
        {"status": 500},
        {"json": {"Subjects": [{"Id": 999, "Name": "Inny"}]}},
    ],
)
def test_the_warning_names_subjects_when_the_lesson_was_found(
    subjects, client, librus, caplog
):
    librus.add_api("Subjects", **subjects)
    librus.add_api("Users", "api/users.json")
    _with_note(librus, json=_lessons((301, 101)))

    assert _summaries(_get(client)) == ["[Zadanie] T"]
    assert "1 assignment(s)" in caplog.text
    assert "the Subjects lookup did not give one" in caplog.text
    assert "the Lessons lookup did not give one" not in caplog.text


def test_a_new_lesson_is_looked_up_again(client, librus):
    librus.add_lookups()
    _with_note(librus, json=_lessons((999, 101)))
    librus.add_api("Lessons", json=_lessons((301, 101)))

    assert _summaries(_get(client)) == ["[Zadanie] Matematyka - T"]
    assert librus.calls_to("/Lessons") == 2


@pytest.mark.parametrize(
    "extra", [{"Subject": {"Id": 101}, "Lesson": {"Id": 301}}, {"Lesson": None}]
)
def test_lessons_are_not_asked_for_without_a_need(extra, client, librus):
    librus.add_lookups()
    _with_note(librus, {"Id": 1, "DueDate": "2026-03-09", **extra})

    assert _get(client).status_code == 200
    assert librus.calls_to("/Lessons") == 0


@pytest.mark.parametrize("lesson", ["301", 301, [301], {"Id": [301]}, {"Id": "301"}])
def test_an_odd_lesson_reference_does_not_break_the_feed(lesson, client, librus):
    librus.add_lookups()
    _with_note(librus, {**NOTE, "Lesson": lesson})

    assert _summaries(_get(client)) == ["[Zadanie] T"]


def test_the_subjects_filter_uses_the_subject_of_the_lesson(client, librus):
    librus.add_all()

    assert _summaries(_get(client, "subjects=Matematyka")) == [
        "[Zadanie] Matematyka - Zadania ze strony 42",
        "[Zadanie] Plakat o lesie",
    ]


def test_a_filter_keeps_homework_when_the_lesson_subject_has_no_name(client, librus):
    librus.add_api("Subjects", status=500)
    librus.add_api("Users", "api/users.json")
    _with_note(librus, json=_lessons((301, 101)))

    assert _summaries(_get(client, "subjects=Biologia")) == ["[Zadanie] T"]
