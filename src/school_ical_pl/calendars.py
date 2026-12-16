"""The RFC 5545 side both feeds share: the calendar skeleton, event stamps, time zones and the
UIDs of timetable lessons.
"""

import hashlib
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

from icalendar import Calendar

from school_ical_pl import __version__
from school_ical_pl.models import Lesson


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


def _part(item_id: object, name: str) -> str:
    """The id; without one, a short hash of the name, which keeps the name out of the UID."""
    if item_id is not None:
        return str(item_id)
    return hashlib.sha1(name.encode(), usedforsecurity=False).hexdigest()[:8]


def lesson_uids(lessons: Sequence[Lesson], login: str, domain: str) -> list[str]:
    """One UID per lesson, in the same order.

    A lesson alone in its slot (date and lesson number) keeps the UID subscribers already have.
    Lessons that share a slot, as group splits do, also get their subject and teacher, and a
    running number if even those match.
    """
    slots = Counter((lesson.date_key, lesson.number) for lesson in lessons)
    seen: Counter[str] = Counter()
    uids: list[str] = []
    for lesson in lessons:
        uid = f"librus-{login}-{lesson.date_key}-{lesson.number}"
        if slots[lesson.date_key, lesson.number] > 1:
            subject = _part(lesson.subject_id, lesson.subject)
            uid = f"{uid}-{subject}-{_part(lesson.teacher_id, lesson.teacher)}"
            seen[uid] += 1
            if seen[uid] > 1:
                uid = f"{uid}-{seen[uid]}"
        uids.append(f"{uid}@{domain}")
    return uids
