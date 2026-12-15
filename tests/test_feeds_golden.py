"""Golden-file snapshots of today's output for the two feeds, with a frozen clock.

Review a golden diff like code: it is the behaviour users' calendar apps see today. The files
deliberately keep the known defects (no DTSTAMP, no VTIMEZONE, colliding UIDs for parallel
groups, a fixed UID domain); later refactor steps change them in the same PR as the fix.
"""

from conftest import LOGIN, assert_golden, auth

# Quirk, kept on purpose: app.py passes "text/calendar; charset=utf-8" as the mimetype and Flask
# appends the charset once more. Harmless to clients; a later step may tidy it (golden unaffected).
CONTENT_TYPE = "text/calendar; charset=utf-8; charset=utf-8"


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
