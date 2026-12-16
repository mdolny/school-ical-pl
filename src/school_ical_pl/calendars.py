"""The RFC 5545 side both feeds share: the calendar skeleton, event stamps, time zones and
reminders.
"""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from icalendar import Alarm, Calendar, Event

from school_ical_pl import __version__


def new_calendar(title: str, child_name: str, tz: ZoneInfo) -> Calendar:
    """An empty feed. The PRODID names the product only: no child and no owner's domain."""
    cal = Calendar()
    cal.add("prodid", f"-//school-ical-pl//{__version__}//EN")
    cal.add("version", "2.0")
    cal.add("X-WR-CALNAME", f"{title} - {child_name}")
    cal.add("NAME", f"{title} - {child_name}")
    cal.add("X-WR-TIMEZONE", tz.key)
    cal.add("CALSCALE", "GREGORIAN")
    cal.add("METHOD", "PUBLISH")
    return cal


def to_ics(cal: Calendar, stamp: datetime) -> bytes:
    """Stamp every event, add a VTIMEZONE for each TZID in use, and serialize.

    `stamp` (UTC) is when the data was fetched, not when it is rendered, so that a feed whose data
    did not change stays byte for byte the same.
    """
    for event in cal.walk("VEVENT"):
        event.add("dtstamp", stamp)
    cal.add_missing_timezones()
    ics: bytes = cal.to_ical()
    return ics


def add_reminder(event: Event, days_before: int, at: time, tz: ZoneInfo) -> Event:
    """A copy of `event` that rings `days_before` days before its date, at `at` local time.

    The trigger is relative to the start (midnight for an all-day event), in real time, so it
    holds across a clock change.
    """
    start = event["dtstart"].dt
    if not isinstance(start, datetime):
        start = datetime.combine(start, time(), tz)
    ring = datetime.combine(start.date() - timedelta(days=days_before), at, tz)
    alarm = Alarm()
    alarm.add("action", "DISPLAY")
    alarm.add("description", event["summary"])
    alarm.add("trigger", ring.astimezone(UTC) - start.astimezone(UTC))
    reminded: Event = event.copy()
    reminded.subcomponents = [*event.subcomponents, alarm]
    return reminded
