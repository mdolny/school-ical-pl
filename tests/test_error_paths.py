"""Failure handling and malformed upstream data, as the unchanged app.py deals with them today."""

import pytest
from conftest import API, LOGIN, PORTAL, auth, fixture_json
from icalendar import Calendar


def _uids(data: bytes):
    return [
        str(c["UID"]).split("@")[0]
        for c in Calendar.from_ical(data).walk()
        if c.name == "VEVENT"
    ]


def _signed_in(librus, *, fresh_token=True):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    if fresh_token:
        librus.add_fresh_token()


def test_a_relative_redirect_in_the_login_chain_is_a_503(
    client, librus, frozen_time, clock
):
    librus.add_portal_login(first_location="/konto-librus/relative")
    librus.add_portal_token()
    librus.add_accounts()

    assert client.get(auth("/")).status_code == 503
    assert librus.calls_to("oauth2/access_token") == 0


@pytest.mark.parametrize("feed", ["calendar", "events"])
def test_when_the_api_token_cannot_be_fetched_the_answer_is_503_without_a_second_login(
    client, librus, frozen_time, clock, feed
):
    _signed_in(librus, fresh_token=False)
    librus.add_lookups()
    librus.mock.get(
        f"{PORTAL}/api/v3/SynergiaAccounts/fresh/{LOGIN}", status=500
    )  # the API token cannot be fetched

    response = client.get(auth(f"/{LOGIN}/{feed}.ics"))

    assert (response.status_code, response.get_data(as_text=True)) == (
        503,
        "Service temporarily unavailable",
    )
    assert response.headers["Retry-After"] == "300"
    # A 5xx says nothing about the password: no retry login (F3; it used to log in twice).
    assert librus.calls_to("login/action") == 1


@pytest.mark.parametrize("feed", ["calendar", "events"])
def test_the_next_request_after_a_failed_token_fetch_tries_again_and_works(
    client, librus, frozen_time, clock, feed
):
    _signed_in(librus)
    librus.add_lookups()
    librus.add_events()
    librus.add_timetable()
    # The first token request fails, the second succeeds.
    librus.mock.replace(
        "GET", f"{PORTAL}/api/v3/SynergiaAccounts/fresh/{LOGIN}", status=500
    )
    assert client.get(auth(f"/{LOGIN}/{feed}.ics")).status_code == 503
    librus.add_fresh_token()
    librus.mock.replace(
        "GET",
        f"{PORTAL}/api/v3/SynergiaAccounts/fresh/{LOGIN}",
        json=fixture_json(f"portal/fresh_{LOGIN}.json"),
    )

    response = client.get(auth(f"/{LOGIN}/{feed}.ics"))

    assert response.status_code == 200
    assert librus.calls_to("login/action") == 1


def test_failed_users_and_categories_lookups_leave_teachers_and_categories_out(
    client, librus, frozen_time, clock
):
    _signed_in(librus)
    librus.add_api("Subjects", "api/subjects.json")
    librus.add_api("Users", status=500)
    librus.add_api("HomeWorks/Categories", status=500)
    librus.add_events()

    calendar = Calendar.from_ical(client.get(auth(f"/{LOGIN}/events.ics")).data)
    first = next(c for c in calendar.walk() if c.name == "VEVENT")

    assert str(first["SUMMARY"]) == "[Wydarzenie] Matematyka - Ułamki zwykłe"
    assert "Nauczyciel" not in str(first["DESCRIPTION"])


def test_malformed_conference_and_free_day_entries_are_skipped_or_fall_back_to_all_day(
    client, librus, frozen_time, clock
):
    _signed_in(librus)
    librus.add_lookups()
    librus.add_api("HomeWorks", json={"HomeWorks": []})
    librus.add_api(
        "ParentTeacherConferences",
        json={
            "ParentTeacherConferences": [
                {"Id": 1, "Topic": "No date"},
                {"Id": 2, "Date": "not-a-date"},
                {
                    "Id": 3,
                    "Date": "2026-03-18",
                    "Topic": "Bad time",
                    "Time": "zz:zz:zz",
                },
            ]
        },
    )
    librus.add_api(
        "SchoolFreeDays",
        json={
            "SchoolFreeDays": [
                {"Id": 4, "DateFrom": ""},
                {"Id": 5, "DateFrom": "not-a-date", "DateTo": "2026-03-20"},
                {"Id": 6, "DateFrom": "2026-03-20", "DateTo": "not-a-date"},
                {"Id": 7, "DateFrom": "2026-03-23", "DateTo": "2026-03-24"},
            ]
        },
    )

    data = client.get(auth(f"/{LOGIN}/events.ics")).data

    assert _uids(data) == ["librus-ptc-7000101-3", "librus-freeday-7000101-7"]
    bad_time = next(c for c in Calendar.from_ical(data).walk() if c.name == "VEVENT")
    assert "DTEND" not in bad_time  # an unreadable time falls back to an all-day event


def test_a_null_timetable_in_a_good_response_still_raises_and_is_not_cached_as_empty(
    client, librus, frozen_time, clock
):
    """`{"Timetable": null}` raised AttributeError in the pre-models build; it must not become a skipped week."""
    from school_ical_pl.cache import Reading
    from school_ical_pl.feeds import build_ics
    from school_ical_pl.filters import FeedFilter

    _signed_in(librus)
    librus.add_lookups()
    librus.add_events()
    librus.mock.get(f"{API}/Timetables", json={"Timetable": None})

    assert client.get(auth("/")).status_code == 200  # signs in and loads the children
    rt = client.application.extensions["school_ical_pl"]
    with pytest.raises(AttributeError, match="items"):
        build_ics(rt, LOGIN, Reading(rt.cache), FeedFilter())

    response = client.get(auth(f"/{LOGIN}/calendar.ics"))

    assert response.status_code == 503  # the route's retry fails the same way
    assert (
        rt.state.caches[LOGIN].ics is None
    )  # no empty calendar is kept for 30 minutes
