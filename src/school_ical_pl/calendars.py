"""The RFC 5545 side both feeds share: the calendar skeleton, event stamps and time zones."""

from datetime import datetime
from zoneinfo import ZoneInfo

from icalendar import Calendar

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
