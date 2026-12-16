"""The two iCalendar feeds: the timetable and the events (exams, conferences, free days).

The builders turn parsed models into events (`parse.py` does the JSON); nothing here reads raw dicts.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from icalendar import Calendar
from icalendar import Event as ICalEvent

from school_ical_pl.api import api_get, get_lookups
from school_ical_pl.config import Settings
from school_ical_pl.errors import FeatureUnavailable, PortalChanged, UpstreamError
from school_ical_pl.models import (
    Exam,
    FeedCache,
    FreeDay,
    JsonObject,
    Lesson,
    Lookups,
    Meeting,
    Window,
)
from school_ical_pl.parse import (
    parse_exams,
    parse_free_days,
    parse_meetings,
    parse_timetable,
)
from school_ical_pl.portal import Runtime, get_api_token

log = logging.getLogger(__name__)


def _new_calendar(
    product: str, title: str, child_name: str, uid_domain: str
) -> Calendar:
    cal = Calendar()
    cal.add("prodid", f"-//{product}//{child_name}//{uid_domain}//")
    cal.add("version", "2.0")
    cal.add("X-WR-CALNAME", f"{title} - {child_name}")
    cal.add("NAME", f"{title} - {child_name}")
    cal.add("X-WR-TIMEZONE", "Europe/Warsaw")
    cal.add("CALSCALE", "GREGORIAN")
    cal.add("METHOD", "PUBLISH")
    return cal


def _fetch_items(
    rt: Runtime, login: str, endpoint: str, child_name: str, *, required: bool
) -> list[JsonObject]:
    """The list under `endpoint` in the response.

    A required section that cannot be fetched raises, so the build fails instead of producing a feed
    with that section silently missing (the caller serves the stale feed or a 503). An optional
    section is logged and left out; a 403/404 means the account has no such feature, which is
    logged once per child and endpoint.
    """
    try:
        data = api_get(rt, login, endpoint)
        if required and endpoint not in data:
            raise PortalChanged(f"API {endpoint}: the key {endpoint!r} is missing")
        items: list[JsonObject] = data.get(endpoint, [])
    except FeatureUnavailable as e:
        if required:
            raise
        _log_unavailable_once(rt, login, endpoint, child_name, e)
        return []
    except UpstreamError as e:
        if required:
            raise
        log.warning(f"{endpoint} fetch failed for {child_name}: {e}")
        return []
    log.info(f"Fetched {len(items)} {endpoint} for {child_name}")
    return items


def _log_unavailable_once(
    rt: Runtime, login: str, endpoint: str, child_name: str, error: UpstreamError
) -> None:
    key = (login, endpoint)
    if key not in rt.state.unavailable_logged:
        rt.state.unavailable_logged.add(key)
        log.warning(f"{endpoint} is not available for {child_name}: {error}")


def _cached(
    rt: Runtime,
    login: str,
    caches: dict[str, FeedCache],
    build: Callable[[Runtime, str], bytes],
    message: str,
) -> bytes:
    """The cached feed for `login`, rebuilt when it is older than the cache TTL."""
    if login not in caches:
        caches[login] = FeedCache()
    cache = caches[login]
    now = rt.clock()
    if cache.ics is None or (now - cache.ts) > rt.settings.cache_ttl:
        cache.ics = build(rt, login)
        cache.ts = now
        log.info(f"{message} for {rt.state.children[login].name}")
    return cache.ics


# ---------------------------------------------------------------------------
# Events calendar (exams, PT conferences, free days)
# ---------------------------------------------------------------------------


def _exam_event(
    exam: Exam, lookups: Lookups, login: str, settings: Settings
) -> ICalEvent:
    cat_name = lookups.hw_categories.get(exam.category_id, "Wydarzenie")
    subj_name = lookups.subjects.get(exam.subject_id, "")
    teacher = lookups.users.get(exam.teacher_id, "")

    # Build summary: [Category] Subject - Content
    summary_parts = [f"[{cat_name}]"]
    if subj_name:
        summary_parts.append(subj_name)
    if exam.content:
        summary_parts.append(f"- {exam.content}")

    ev = ICalEvent()
    ev.add("uid", f"librus-event-{login}-{exam.id}@{settings.uid_domain}")
    ev.add("summary", " ".join(summary_parts))

    # If we have a specific time, create a timed event; otherwise all-day
    if exam.time_from:
        try:
            dt_start = datetime.strptime(
                f"{exam.day.isoformat()} {exam.time_from}", "%Y-%m-%d %H:%M"
            ).replace(tzinfo=settings.tz)
            ev.add("dtstart", dt_start)
            ev.add("dtend", dt_start + timedelta(minutes=45))
        except ValueError:
            ev.add("dtstart", exam.day)
    else:
        ev.add("dtstart", exam.day)

    desc_parts = []
    if exam.content:
        desc_parts.append(exam.content)
    if teacher:
        desc_parts.append(f"Nauczyciel: {teacher}")
    if cat_name:
        desc_parts.append(f"Typ: {cat_name}")
    if exam.lesson_no:
        desc_parts.append(f"Lekcja nr: {exam.lesson_no}")
    if desc_parts:
        ev.add("description", "\n".join(desc_parts))
    return ev


def _meeting_event(
    meeting: Meeting, lookups: Lookups, login: str, settings: Settings
) -> ICalEvent:
    teacher = lookups.users.get(meeting.teacher_id, "")

    ev = ICalEvent()
    ev.add("uid", f"librus-ptc-{login}-{meeting.id}@{settings.uid_domain}")
    ev.add("summary", f"[Zebranie] {meeting.topic}")

    if meeting.time and meeting.time != "00:00:00":
        try:
            time_str = meeting.time[:5]  # HH:MM from HH:MM:SS
            dt_start = datetime.strptime(
                f"{meeting.day.isoformat()} {time_str}", "%Y-%m-%d %H:%M"
            ).replace(tzinfo=settings.tz)
            ev.add("dtstart", dt_start)
            ev.add("dtend", dt_start + timedelta(hours=1))
        except ValueError:
            ev.add("dtstart", meeting.day)
    else:
        ev.add("dtstart", meeting.day)

    desc_parts = [meeting.topic]
    if teacher:
        desc_parts.append(f"Nauczyciel: {teacher}")
    ev.add("description", "\n".join(desc_parts))
    return ev


def _free_day_event(free_day: FreeDay, login: str, settings: Settings) -> ICalEvent:
    ev = ICalEvent()
    ev.add("uid", f"librus-freeday-{login}-{free_day.id}@{settings.uid_domain}")
    ev.add("summary", f"[Wolne] {free_day.name}")
    ev.add("dtstart", free_day.date_from)
    # iCal all-day events: DTEND is exclusive, so add 1 day
    ev.add("dtend", free_day.date_to + timedelta(days=1))
    ev.add("description", free_day.name)
    return ev


def _window(settings: Settings) -> Window:
    """From 2 weeks ago up to WEEKS_AHEAD weeks into the future."""
    today = datetime.now(settings.tz).date()
    return Window(
        start=today - timedelta(weeks=2),
        end=today + timedelta(weeks=settings.weeks_ahead),
    )


def build_events_ics(rt: Runtime, login: str) -> bytes:
    get_api_token(rt, login)
    child_name = rt.state.children[login].name
    lookups = get_lookups(rt, login)
    settings = rt.settings

    cal = _new_calendar(
        "Librus Synergia Events", "Synergia Wydarzenia", child_name, settings.uid_domain
    )
    window = _window(settings)

    # --- 1. HomeWorks (exams, quizzes, projects, etc.) ---
    homeworks = _fetch_items(rt, login, "HomeWorks", child_name, required=True)
    for exam in parse_exams(homeworks, window):
        cal.add_component(_exam_event(exam, lookups, login, settings))

    # --- 2. ParentTeacherConferences ---
    conferences = _fetch_items(
        rt, login, "ParentTeacherConferences", child_name, required=False
    )
    for meeting in parse_meetings(conferences, window):
        cal.add_component(_meeting_event(meeting, lookups, login, settings))

    # --- 3. SchoolFreeDays ---
    free_days = _fetch_items(rt, login, "SchoolFreeDays", child_name, required=False)
    for free_day in parse_free_days(free_days, window):
        cal.add_component(_free_day_event(free_day, login, settings))

    ics: bytes = cal.to_ical()
    return ics


def get_cached_events_ics(rt: Runtime, login: str) -> bytes:
    return _cached(
        rt, login, rt.state.event_caches, build_events_ics, "Events cache updated"
    )


# ---------------------------------------------------------------------------
# iCal builder (timetable)
# ---------------------------------------------------------------------------


def _lesson_event(lesson: Lesson, login: str, settings: Settings) -> ICalEvent:
    ev = ICalEvent()
    ev.add(
        "uid", f"librus-{login}-{lesson.date_key}-{lesson.number}@{settings.uid_domain}"
    )
    summary = (
        f"[Zastępstwo] {lesson.subject}" if lesson.substitution else lesson.subject
    )
    ev.add("summary", summary)
    ev.add(
        "dtstart",
        datetime.strptime(
            f"{lesson.date_key} {lesson.hour_from}", "%Y-%m-%d %H:%M"
        ).replace(tzinfo=settings.tz),
    )
    ev.add(
        "dtend",
        datetime.strptime(
            f"{lesson.date_key} {lesson.hour_to}", "%Y-%m-%d %H:%M"
        ).replace(tzinfo=settings.tz),
    )
    if lesson.teacher:
        ev.add("description", lesson.teacher)
    return ev


def _fetch_week(rt: Runtime, login: str, week_str: str) -> list[Lesson]:
    """The lessons of one week. A week that cannot be fetched raises: a timetable with a hole in it
    is worse than the last good one.

    Parsing happens after the fetch: a response that arrives but holds a null `Timetable` still
    raises (AttributeError), as it always did.
    """
    data = api_get(rt, login, f"Timetables?weekStart={week_str}")
    try:
        timetable: JsonObject = data["Timetable"]
    except KeyError:
        raise PortalChanged("API Timetables: the key 'Timetable' is missing") from None
    return parse_timetable(timetable)


def build_ics(rt: Runtime, login: str) -> bytes:
    get_api_token(rt, login)
    child_name = rt.state.children[login].name
    settings = rt.settings

    # Subject and teacher names are embedded directly in the timetable response
    cal = _new_calendar("Librus Synergia", "Synergia", child_name, settings.uid_domain)

    today = datetime.now(settings.tz).date()
    monday = today - timedelta(days=today.weekday())

    for week_offset in range(settings.weeks_ahead):
        week_monday = monday + timedelta(weeks=week_offset)
        week_str = week_monday.strftime("%Y-%m-%d")
        for lesson in _fetch_week(rt, login, week_str):
            cal.add_component(_lesson_event(lesson, login, settings))

    ics: bytes = cal.to_ical()
    return ics


def get_cached_ics(rt: Runtime, login: str) -> bytes:
    return _cached(rt, login, rt.state.caches, build_ics, "Cache updated")
