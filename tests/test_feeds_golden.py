"""Golden-file snapshots of the two feeds, with a frozen clock.

Review a golden diff like code: it is the behaviour users' calendar apps see.
"""

import dataclasses
import re

import pytest
from conftest import GOLDEN, LOGIN, TEST_SETTINGS, assert_golden, auth

from school_ical_pl.links import feed_id
from school_ical_pl.web.app import create_app

CONTENT_TYPE = "text/calendar; charset=utf-8"


def test_timetable_feed_matches_golden(client, librus, frozen_time, clock):
    librus.add_all()

    response = client.get(auth(f"/{LOGIN}/calendar.ics"))

    assert response.status_code == 200
    assert response.headers["Content-Type"] == CONTENT_TYPE
    assert (
        response.headers["Content-Disposition"] == f'attachment; filename="{LOGIN}.ics"'
    )
    assert_golden("calendar.ics", response.data)


def test_events_feed_matches_golden(client, librus, frozen_time, clock):
    librus.add_all()

    response = client.get(auth(f"/{LOGIN}/events.ics"))

    assert response.status_code == 200
    assert response.headers["Content-Type"] == CONTENT_TYPE
    assert (
        response.headers["Content-Disposition"]
        == f'attachment; filename="{LOGIN}-events.ics"'
    )
    assert_golden("events.ics", response.data)


def test_the_events_feed_with_a_reminder_matches_golden(
    client, librus, frozen_time, clock
):
    librus.add_all()

    response = client.get(auth(f"/{LOGIN}/events.ics") + "&reminder=1d@18:00")

    assert response.status_code == 200
    assert_golden("events_reminder.ics", response.data)


def test_homework_feed_matches_golden(client, librus, frozen_time, clock):
    librus.add_all()

    response = client.get(auth(f"/feeds/{feed_id(TEST_SETTINGS, LOGIN)}/homework.ics"))

    assert response.status_code == 200
    assert response.headers["Content-Type"] == CONTENT_TYPE
    assert response.headers["Content-Disposition"] == (
        'attachment; filename="homework.ics"'
    )
    assert_golden("homework.ics", response.data)


@pytest.mark.parametrize("name", ["calendar", "events", "homework"])
def test_the_v2_feed_matches_its_golden_file(name, librus, frozen_time, clock):
    librus.add_all()
    settings = dataclasses.replace(TEST_SETTINGS, uid_scheme="v2")
    http = create_app(settings, clock=clock.monotonic).test_client()

    response = http.get(auth(f"/feeds/{feed_id(settings, LOGIN)}/{name}.ics"))

    assert response.status_code == 200
    assert_golden(f"{name}_v2.ics", response.data)


@pytest.mark.parametrize("name", ["calendar", "events", "homework"])
def test_the_schemes_differ_only_in_the_uid_lines(name):
    v1 = (GOLDEN / f"{name}.ics").read_bytes().split(b"\r\n")
    v2 = (GOLDEN / f"{name}_v2.ics").read_bytes().split(b"\r\n")

    changed = [(old, new) for old, new in zip(v1, v2, strict=True) if old != new]
    uids = [new for _, new in changed]

    assert len(changed) == sum(line.startswith(b"UID:") for line in v1) > 0
    assert len(set(uids)) == len(uids)
    assert all(
        re.fullmatch(rb"UID:[0-9a-f]{40}@school-ical-pl\.invalid", u) for u in uids
    )
    assert not any(part in u for u in uids for part in (LOGIN.encode(), b"Ala"))
