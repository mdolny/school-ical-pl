"""Polish and English feed labels (T11, AC6.2): `?lang=`, the FEED_LANG default, and what is never
translated.
"""

import dataclasses
from datetime import timedelta

import pytest
import time_machine
from conftest import (
    API,
    FROZEN_NOW,
    LOGIN,
    TEST_SETTINGS,
    assert_golden,
    auth,
    load_app_copy,
)
from icalendar import Calendar

from school_ical_pl.config import Settings
from school_ical_pl.i18n import EN, LANGUAGES, PL, labels
from school_ical_pl.links import feed_id
from school_ical_pl.web.app import create_app

FID = feed_id(TEST_SETTINGS, LOGIN)
KINDS = ["calendar", "events", "homework"]
CHILD = "Ala Testowa"


def _url(kind, query=""):
    return auth(f"/feeds/{FID}/{kind}.ics") + (f"&{query}" if query else "")


def _get(client, kind, query="", later=timedelta(), headers=None):
    with time_machine.travel(FROZEN_NOW + later, tick=False):
        return client.get(_url(kind, query), headers=headers)


def _calendar(response):
    assert response.status_code == 200, response.data
    return Calendar.from_ical(response.data)


def _events(response):
    return [c for c in _calendar(response).walk() if c.name == "VEVENT"]


def _texts(response, field):
    return [str(e.get(field, "")) for e in _events(response)]


def _signed_in(librus):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()


def _app(clock, **changes):
    settings = dataclasses.replace(TEST_SETTINGS, **changes)
    return create_app(settings, clock=clock.monotonic).test_client()


def test_both_languages_have_every_label():
    assert LANGUAGES == (PL, EN)
    for field in dataclasses.fields(labels(EN)):
        assert getattr(labels(EN), field.name), field.name
        if field.name not in ("exam", "quiz"):  # Polish keeps Librus's category names
            assert getattr(labels(PL), field.name), field.name


@pytest.mark.parametrize(
    "kind,query", [("calendar", "cancelled=strike"), ("events", ""), ("homework", "")]
)
def test_the_english_feed_matches_its_golden_file(kind, query, client, librus, clock):
    librus.add_all()

    response = _get(client, kind, f"lang=en&{query}")

    assert response.status_code == 200
    assert_golden(f"{kind}_en.ics", response.data)


@pytest.mark.parametrize("kind", KINDS)
def test_polish_is_the_default(kind, client, librus):
    librus.add_all()

    assert _get(client, kind, "lang=pl").data == _get(client, kind).data


@pytest.mark.parametrize(
    "kind,name",
    [
        ("calendar", "Synergia"),
        ("events", "Synergia Events"),
        ("homework", "Synergia Homework"),
    ],
)
def test_the_feed_name_is_in_the_chosen_language(kind, name, client, librus):
    librus.add_all()

    calendar = _calendar(_get(client, kind, "lang=en"))

    assert str(calendar["X-WR-CALNAME"]) == f"{name} - {CHILD}"
    assert str(calendar["NAME"]) == f"{name} - {CHILD}"


@pytest.mark.parametrize("kind", KINDS)
def test_the_language_changes_no_uid_and_no_time(kind, client, librus):
    librus.add_all()
    polish = _events(_get(client, kind))

    english = _events(_get(client, kind, "lang=en"))

    assert [(e["UID"], e["DTSTART"].dt) for e in english] == [
        (e["UID"], e["DTSTART"].dt) for e in polish
    ]


def test_timetable_labels(client, librus):
    librus.add_all()

    summaries = _texts(_get(client, "calendar", "lang=en&cancelled=show"), "SUMMARY")

    assert "[Cancelled] Biologia" in summaries
    assert "[Substitute] Biologia" in summaries


def test_events_labels_leave_librus_names_alone(client, librus):
    librus.add_all()

    response = _get(client, "events", "lang=en")

    summaries = _texts(response, "SUMMARY")
    assert "[Exam] Matematyka - Ułamki zwykłe" in summaries
    assert any(s.startswith("[Quiz] Język polski - ") for s in summaries)
    assert "[Event]" in summaries  # an entry whose category has no name
    assert any(s.startswith("[Meeting] ") for s in summaries)
    assert any(s.startswith("[Day off] ") for s in summaries)
    text = "\n".join(_texts(response, "DESCRIPTION"))
    assert "Teacher: " in text and "Type: Exam" in text and "Lesson: 3" in text
    assert not any(word in text for word in ("Nauczyciel:", "Typ:", "Lekcja nr:"))


def test_a_category_that_is_no_exam_or_quiz_keeps_its_name(client, librus):
    _signed_in(librus)
    librus.add_api(
        "HomeWorks",
        json={"HomeWorks": [{"Id": 1, "Date": "2026-03-10", "Category": {"Id": 7}}]},
    )
    librus.add_api(
        "HomeWorks/Categories",
        json={"Categories": [{"Id": 7, "Name": "Praca domowa"}]},
    )
    librus.add_lookups()
    librus.add_events()

    assert "[Praca domowa]" in _texts(_get(client, "events", "lang=en"), "SUMMARY")


@pytest.mark.parametrize(
    "query,meeting,free_day",
    [
        ("", "[Zebranie] Zebranie z rodzicami", "[Wolne] Dzień wolny"),
        ("lang=en", "[Meeting] Parent-teacher meeting", "[Day off] Day off"),
    ],
)
def test_entries_without_a_name_get_one_in_the_language(
    query, meeting, free_day, client, librus
):
    _signed_in(librus)
    librus.add_api("HomeWorks", json={"HomeWorks": []})
    librus.add_api(
        "ParentTeacherConferences",
        json={"ParentTeacherConferences": [{"Id": 1, "Date": "2026-03-10"}]},
    )
    librus.add_api(
        "SchoolFreeDays",
        json={"SchoolFreeDays": [{"Id": 2, "DateFrom": "2026-03-11"}]},
    )
    librus.add_lookups()

    assert _texts(_get(client, "events", query), "SUMMARY") == [meeting, free_day]


def test_homework_labels_and_reminder_text(client, librus):
    librus.add_all()

    response = _get(client, "homework", "lang=en&reminder=1d@18:00")

    assert "[Homework] Matematyka - Zadania ze strony 42" in _texts(response, "SUMMARY")
    assert "Teacher: " in "\n".join(_texts(response, "DESCRIPTION"))
    for event in _events(response):
        (alarm,) = event.subcomponents
        assert alarm["DESCRIPTION"] == event["SUMMARY"]
        assert str(alarm["DESCRIPTION"]).startswith("[Homework] ")


def test_the_unavailable_notice_is_in_english(client, librus):
    _signed_in(librus)
    librus.add_api("HomeWorkAssignments", status=403)

    response = _get(client, "homework", "lang=en")

    assert _texts(response, "SUMMARY") == ["[Homework] Homework is not available"]
    (description,) = _texts(response, "DESCRIPTION")
    assert description.startswith("Librus does not give a homework list")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    "query", ["lang=fr", "lang=", "lang=EN", "lang=pl&lang=en", "lang=%FF"]
)
def test_an_unknown_language_is_a_400_and_asks_librus_nothing(
    kind, query, client, librus
):
    librus.add_all()

    response = _get(client, kind, query)

    assert response.status_code == 400
    assert response.get_data(as_text=True) == "Invalid filter: lang"
    assert len(librus.mock.calls) == 0


def test_the_old_addresses_take_the_language_too(client, librus):
    librus.add_all()

    with time_machine.travel(FROZEN_NOW, tick=False):
        response = client.get(auth(f"/{LOGIN}/events.ics") + "&lang=en")

    assert _calendar(response)["X-WR-CALNAME"] == f"Synergia Events - {CHILD}"


@pytest.mark.parametrize("kind", KINDS)
def test_the_default_language_is_a_setting(kind, client, librus, clock):
    librus.add_all()
    english = _app(clock, feed_lang=EN)

    default = _get(english, kind).data

    assert default == _get(client, kind, "lang=en").data
    assert default == _get(english, kind, "lang=en").data
    assert _get(english, kind, "lang=pl").data == _get(client, kind).data


@pytest.mark.parametrize("kind", KINDS)
def test_each_language_has_its_own_etag(kind, client, librus):
    librus.add_all()
    etag = _get(client, kind).headers["ETag"]

    english = _get(client, kind, "lang=en", headers={"If-None-Match": etag})

    assert english.status_code == 200
    assert english.headers["ETag"] != etag


def test_each_language_keeps_its_own_last_good_copy(client, librus, clock):
    librus.add_all()
    polish = _get(client, "events").data
    english = _get(client, "events", "lang=en").data
    librus.mock.remove("GET", f"{API}/HomeWorks")
    librus.add_api("HomeWorks", status=500)
    clock.advance(3600)

    stale_english = _get(client, "events", "lang=en")
    stale_polish = _get(client, "events")

    assert (stale_english.data, stale_polish.data) == (english, polish)
    assert stale_english.headers["Warning"] == stale_polish.headers["Warning"]


def test_the_default_language_by_name_is_the_unfiltered_copy(client, librus, clock):
    librus.add_all()
    _get(client, "events", "lang=pl")

    health = client.get(auth("/health")).get_json()

    assert health["children"][LOGIN]["events_cached"] is True


def test_feed_lang_comes_from_the_environment(monkeypatch, clock):
    required = {"LIBRUS_EMAIL": "a@example.invalid", "LIBRUS_PASS": "x"}
    assert Settings.from_env(required | {"REQUIRE_AUTH": "false"}).feed_lang == PL

    copy = load_app_copy(
        monkeypatch, clock, **required, REQUIRE_AUTH="false", FEED_LANG="en"
    )

    assert copy.app.extensions["school_ical_pl"].settings.feed_lang == EN


def test_an_unknown_feed_lang_stops_the_start(monkeypatch, clock, caplog):
    with pytest.raises(SystemExit):
        load_app_copy(
            monkeypatch,
            clock,
            LIBRUS_EMAIL="a@example.invalid",
            LIBRUS_PASS="x",
            REQUIRE_AUTH="false",
            FEED_LANG="de",
        )

    assert "FEED_LANG must be pl or en" in caplog.text
