"""Tests that assert the CORRECT behaviour for defects that exist today: all are xfail(strict=True).

`strict` makes the suite fail when one of them starts to pass, so the refactor step that fixes the
defect must delete its `xfail` marker in the same PR (that is how it is "flipped").
Task IDs (T4, T6, ...) refer to docs/tasks.md.
"""

import pytest
from conftest import LOGIN, auth
from icalendar import Calendar


def _vevents(data: bytes):
    return [c for c in Calendar.from_ical(data).walk() if c.name == "VEVENT"]


def _expire_everything(clock):
    clock.advance(
        6 * 3600
    )  # past the feed cache (30 min), the API token (5 h) and the lookups (4 h)


# --- F1: an upstream failure becomes an empty feed ---------------------------------------------------


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="F1, fixed in T4: an upstream failure is cached as an empty calendar (app.py ~484-490)",
)
def test_when_every_timetable_week_fails_the_feed_is_a_503_and_not_an_empty_calendar(
    client, librus, frozen_time, clock
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    librus.add_timetable_failure()

    response = client.get(auth(f"/{LOGIN}/calendar.ics"))

    assert response.status_code == 503  # today: 200 with an empty VCALENDAR


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="F1, fixed in T4: an upstream failure is cached as an empty calendar (app.py ~484-490)",
)
def test_when_the_timetable_fails_after_a_good_build_the_last_good_feed_is_kept(
    client, librus, frozen_time, clock
):
    librus.add_all()
    good = client.get(auth(f"/{LOGIN}/calendar.ics"))
    assert _vevents(good.data)  # sanity: the first build is real

    clock.advance(1801)  # the cache expires; the API token is still valid
    librus.mock.reset()
    librus.add_timetable_failure()
    response = client.get(auth(f"/{LOGIN}/calendar.ics"))

    assert (
        response.status_code == 200 and response.data == good.data
    )  # today: 200 with no events


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="F1, fixed in T4: HomeWorks, conferences and free days failing give an empty events feed",
)
def test_when_every_events_source_fails_the_feed_is_a_503_and_not_an_empty_calendar(
    client, librus, frozen_time, clock
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    librus.add_lookups()
    for endpoint in ("HomeWorks", "ParentTeacherConferences", "SchoolFreeDays"):
        librus.add_api(endpoint, status=500)

    response = client.get(auth(f"/{LOGIN}/events.ics"))

    assert response.status_code == 503


# --- Pinned today's behaviour: stale serving when the retry login fails --------------------------------


@pytest.mark.parametrize("path", ["calendar.ics", "events.ics"])
def test_when_the_retry_login_fails_the_last_good_feed_is_served(
    path, client, librus, frozen_time, clock
):
    librus.add_all()
    good = client.get(auth(f"/{LOGIN}/{path}"))
    assert good.status_code == 200

    _expire_everything(clock)
    librus.mock.reset()  # nothing is mocked: every upstream call, the retry login included, fails
    response = client.get(auth(f"/{LOGIN}/{path}"))

    assert response.status_code == 200 and response.data == good.data


# --- Found while writing T1: not in the architecture list, report to the PM -----------------------------


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Found by QA in T1: the route retry drops the stale cache before rebuilding, so when the retry login succeeds and the rebuild then fails, the stale feed is not served (stale serving only works when the retry login itself raises, pinned above). Fixed in T4",
)
def test_when_the_rebuild_raises_the_stale_feed_is_served(
    client, librus, frozen_time, clock
):
    librus.add_all()
    good = client.get(auth(f"/{LOGIN}/calendar.ics"))
    assert good.status_code == 200

    _expire_everything(clock)
    librus.mock.reset()
    librus.add_portal_login()  # the retry logs in again, and that works...
    librus.add_portal_token()
    librus.mock.get(
        "https://portal.librus.pl/api/v3/SynergiaAccounts/fresh/7000101", status=500
    )  # ...the API token does not
    response = client.get(auth(f"/{LOGIN}/calendar.ics"))

    assert response.status_code == 200 and response.data == good.data  # today: 503


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="F7, fixed by unique UIDs in T6 (T8 adds the v2 scheme): lessons that share a slot (group splits) get the same UID",
)
def test_every_timetable_uid_is_unique(client, librus, frozen_time, clock):
    librus.add_all()

    uids = [
        str(e["UID"]) for e in _vevents(client.get(auth(f"/{LOGIN}/calendar.ics")).data)
    ]

    assert len(uids) == len(set(uids))


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Found by QA in T1: token and lookup ages start at 0.0 against time.monotonic(), so a host up for under 5 h never fetches the first API token",
)
def test_the_first_request_works_on_a_host_that_has_just_booted(
    client, librus, frozen_time, clock
):
    clock.now = (
        100.0  # time.monotonic() is the host's uptime on Linux: 100 s after boot
    )
    librus.add_all()

    response = client.get(auth(f"/{LOGIN}/calendar.ics"))

    timetable_call = next(
        c.request for c in librus.mock.calls if "/2.0/Timetables" in c.request.url
    )
    assert (
        timetable_call.headers["Authorization"] == "Bearer fake-api-token-ala"
    )  # today: "Bearer None"
    assert response.status_code == 200
