"""The three iCalendar feeds: the timetable, the events (exams, conferences, free days) and the
homework.

The builders turn parsed models into events (`parse.py` does the JSON); nothing here reads raw dicts.
The models come from the data cache (`cache.py`), so a feed is rendered anew on every request and
upstream is asked only for what is older than its TTL.
"""

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

from icalendar import Event as ICalEvent

from school_ical_pl.api import (
    Names,
    Table,
    api_get,
    complete_lookups,
    get_lookups,
    lesson_subjects,
)
from school_ical_pl.cache import FREE_DAYS_TTL, MAX_STALE_SECONDS, Reading
from school_ical_pl.calendars import add_reminder, new_calendar, to_ics
from school_ical_pl.config import Settings
from school_ical_pl.errors import FeatureUnavailable, PortalChanged
from school_ical_pl.filters import (
    ENTRY_TYPES,
    EXAM,
    FREEDAY,
    HIDE,
    MEETING,
    QUIZ,
    STRIKE,
    FeedFilter,
    entry_type,
)
from school_ical_pl.i18n import Labels, labels
from school_ical_pl.links import child_ref
from school_ical_pl.models import (
    Exam,
    FeedCache,
    FreeDay,
    Homework,
    JsonObject,
    Lesson,
    Lookups,
    Meeting,
    Window,
)
from school_ical_pl.parse import (
    due_day,
    parse_exams,
    parse_free_days,
    parse_homework,
    parse_meetings,
    parse_timetable,
)
from school_ical_pl.portal import Runtime
from school_ical_pl.uids import event_uid, lesson_uids

log = logging.getLogger(__name__)


def _fetch_items(
    rt: Runtime, login: str, endpoint: str, *, required: bool
) -> list[JsonObject]:
    """The list under `endpoint` in the response.

    A section that cannot be fetched raises, so the build fails instead of producing a feed with
    that section silently missing (the caller serves the stale feed or a 503). The one exception: a
    403/404 on an optional section means the account has no such feature, so the section is left
    out and that is logged once per child and endpoint.
    """
    try:
        data = api_get(rt, login, endpoint)
        if required and endpoint not in data:
            raise PortalChanged(f"API {endpoint}: the key {endpoint!r} is missing")
        items: list[JsonObject] = data.get(endpoint, [])
    except FeatureUnavailable as e:
        if required:
            raise
        _log_unavailable_once(rt, login, endpoint, e)
        return []
    log.info(f"Fetched {len(items)} {endpoint} for {child_ref(rt.settings, login)}")
    return items


def _log_unavailable_once(
    rt: Runtime, login: str, endpoint: str, error: FeatureUnavailable
) -> None:
    key = (login, endpoint)
    if key not in rt.state.unavailable_logged:
        rt.state.unavailable_logged.add(key)
        ref = child_ref(rt.settings, login)
        log.warning(f"{endpoint} is not available for {ref}: {error}")


def _section[M: (Exam, Meeting, FreeDay)](
    rt: Runtime,
    login: str,
    reading: Reading,
    endpoint: str,
    parse: Callable[[list[JsonObject], Window], list[M]],
    *,
    ttl: float,
    required: bool,
) -> list[M]:
    """The parsed models of one events section, cached for `ttl` seconds.

    Parsing keeps what can enter the window while the entry may still be served (`max_stale`);
    the caller filters by today's window.
    """

    def load() -> list[M]:
        items = _fetch_items(rt, login, endpoint, required=required)
        window = _window(rt.settings)
        margin = timedelta(seconds=MAX_STALE_SECONDS, days=1)
        return parse(items, Window(window.start, window.end + margin))

    return reading.get((login, endpoint), ttl, load)


def _cached(
    rt: Runtime,
    login: str,
    kind: str,
    build: Callable[[Runtime, str, Reading, FeedFilter], bytes],
    reading: Reading,
    feed_filter: FeedFilter,
) -> bytes:
    """Build the feed and keep it as the last good one, dated by the oldest data in it."""
    caches = rt.state.feed_caches(kind)
    plain = feed_filter == FeedFilter()
    if plain:
        caches.setdefault(login, FeedCache())
    ics = build(rt, login, reading, feed_filter)
    entry = FeedCache(ics, rt.clock() - reading.oldest)
    if plain:
        caches[login] = entry
    else:
        rt.state.filtered.put((kind, login, feed_filter), entry)
    return ics


# ---------------------------------------------------------------------------
# Events calendar (exams, PT conferences, free days)
# ---------------------------------------------------------------------------


def _words(settings: Settings, feed_filter: FeedFilter) -> Labels:
    return labels(feed_filter.lang or settings.feed_lang)


def _category_word(exam: Exam, lookups: Lookups, words: Labels) -> str:
    if exam.category_id not in lookups.hw_categories:
        return words.event
    name = lookups.hw_categories[exam.category_id]
    kind = entry_type(name or "")
    return {EXAM: words.exam, QUIZ: words.quiz}.get(kind) or name


def _exam_event(
    exam: Exam, lookups: Lookups, login: str, settings: Settings, words: Labels
) -> ICalEvent:
    cat_name = _category_word(exam, lookups, words)
    subj_name = lookups.subjects.get(exam.subject_id, "")
    teacher = lookups.users.get(exam.teacher_id, "")

    # Build summary: [Category] Subject - Content
    summary_parts = [f"[{cat_name}]"]
    if subj_name:
        summary_parts.append(subj_name)
    if exam.content:
        summary_parts.append(f"- {exam.content}")

    ev = ICalEvent()
    ev.add("uid", event_uid(settings, login, "exam", exam.id))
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
        desc_parts.append(f"{words.teacher}: {teacher}")
    if cat_name:
        desc_parts.append(f"{words.entry_type}: {cat_name}")
    if exam.lesson_no:
        desc_parts.append(f"{words.lesson_number}: {exam.lesson_no}")
    if desc_parts:
        ev.add("description", "\n".join(desc_parts))
    return ev


def _meeting_event(
    meeting: Meeting, lookups: Lookups, login: str, settings: Settings, words: Labels
) -> ICalEvent:
    teacher = lookups.users.get(meeting.teacher_id, "")
    topic = words.meeting_topic if meeting.topic is None else meeting.topic

    ev = ICalEvent()
    ev.add("uid", event_uid(settings, login, "meeting", meeting.id))
    ev.add("summary", f"[{words.meeting}] {topic}")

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

    desc_parts = [topic]
    if teacher:
        desc_parts.append(f"{words.teacher}: {teacher}")
    ev.add("description", "\n".join(desc_parts))
    return ev


def _free_day_event(
    free_day: FreeDay, login: str, settings: Settings, words: Labels
) -> ICalEvent:
    name = words.free_day_name if free_day.name is None else free_day.name
    ev = ICalEvent()
    ev.add("uid", event_uid(settings, login, "freeday", free_day.id))
    ev.add("summary", f"[{words.free_day}] {name}")
    ev.add("dtstart", free_day.date_from)
    # iCal all-day events: DTEND is exclusive, so add 1 day
    ev.add("dtend", free_day.date_to + timedelta(days=1))
    ev.add("description", name)
    return ev


def _window(settings: Settings) -> Window:
    """From 2 weeks ago up to WEEKS_AHEAD weeks into the future."""
    today = datetime.now(settings.tz).date()
    return Window(
        start=today - timedelta(weeks=2),
        end=today + timedelta(weeks=settings.weeks_ahead),
    )


def _events_sections(
    rt: Runtime, login: str, reading: Reading
) -> tuple[list[Exam], list[Meeting], list[FreeDay]]:
    ttl = rt.settings.cache_ttl
    # Required section first: if Librus is unreachable, nothing else is tried.
    exams = _section(
        rt, login, reading, "HomeWorks", parse_exams, ttl=ttl, required=True
    )
    meetings = _section(
        rt,
        login,
        reading,
        "ParentTeacherConferences",
        parse_meetings,
        ttl=ttl,
        required=False,
    )
    free_days = _section(
        rt,
        login,
        reading,
        "SchoolFreeDays",
        parse_free_days,
        ttl=FREE_DAYS_TTL,
        required=False,
    )
    return exams, meetings, free_days


def _subject_passes(
    subject_id: int | None, lookups: Lookups, feed_filter: FeedFilter
) -> bool:
    """A subject that no list names cannot be told from a wanted one, so it passes."""
    if subject_id is not None and subject_id not in lookups.subjects:
        return True
    return feed_filter.wants_subject(lookups.subjects.get(subject_id, ""))


def _type_passes(exam: Exam, lookups: Lookups, feed_filter: FeedFilter) -> bool:
    """A category that no list names counts as `other`, and never hides its entry: it may be an
    exam. Only a filter without any kind of entry leaves it out.
    """
    name = lookups.hw_categories.get(exam.category_id)
    if name is None and exam.category_id is not None:
        return any(feed_filter.wants_type(kind) for kind in ENTRY_TYPES)
    return feed_filter.wants_type(entry_type(name or ""))


def _wanted_exams(
    exams: list[Exam], lookups: Lookups, feed_filter: FeedFilter
) -> list[Exam]:
    """The entries the filter lets through.

    A table that failed to load is empty. Filtering without it would be a guess, so the build
    fails instead and the last good copy, or a 503, is served.
    """
    by_subject = feed_filter.subjects is not None
    if by_subject and not lookups.subjects and any(x.subject_id for x in exams):
        raise LookupError("no subject names to filter by")
    by_type = feed_filter.needs_categories
    if by_type and not lookups.hw_categories and any(x.category_id for x in exams):
        raise LookupError("no category names to filter by")
    return [
        exam
        for exam in exams
        if _type_passes(exam, lookups, feed_filter)
        and _subject_passes(exam.subject_id, lookups, feed_filter)
    ]


def build_events_ics(
    rt: Runtime, login: str, reading: Reading, feed_filter: FeedFilter
) -> bytes:
    child_name = rt.state.children[login].name
    settings = rt.settings
    exams, meetings, free_days = _events_sections(rt, login, reading)
    window = _window(settings)
    in_window = [exam for exam in exams if window.contains(exam.day)]
    lookups = complete_lookups(
        rt,
        login,
        reading,
        get_lookups(rt, login, reading),
        subject_ids=[exam.subject_id for exam in in_window],
        category_ids=[exam.category_id for exam in in_window],
    )
    words = _words(settings, feed_filter)
    events = [
        _exam_event(exam, lookups, login, settings, words)
        for exam in _wanted_exams(in_window, lookups, feed_filter)
    ]
    if feed_filter.wants_type(MEETING):
        events += [
            _meeting_event(meeting, lookups, login, settings, words)
            for meeting in meetings
            if window.contains(meeting.day)
        ]
    if feed_filter.wants_type(FREEDAY):
        events += [
            _free_day_event(free_day, login, settings, words)
            for free_day in free_days
            if window.overlaps(free_day.date_from, free_day.date_to)
        ]

    cal = new_calendar(words.events_calendar, child_name, settings.tz)
    reminder = feed_filter.reminder
    for event in events:
        if reminder:
            event = add_reminder(event, reminder.days_before, reminder.at, settings.tz)
        cal.add_component(event)
    return to_ics(cal, reading.newest)


def get_events_ics(
    rt: Runtime, login: str, reading: Reading, feed_filter: FeedFilter
) -> bytes:
    return _cached(
        rt, login, "events", build_events_ics, reading, feed_filter=feed_filter
    )


# ---------------------------------------------------------------------------
# Homework calendar (assignments)
# ---------------------------------------------------------------------------

# Seen in one live check (2026-12-17). Its items name a lesson (`Lesson.Id`), no subject.
HOMEWORK_ENDPOINT = "HomeWorkAssignments"


def _check_due_dates(items: list[JsonObject], ref: str) -> None:
    """Count the assignments that cannot be placed, without their content.

    A list with none that can is a changed response, not a child without homework.
    """
    unusable = sum(1 for item in items if due_day(item) is None)
    if not unusable:
        return
    found = f"{unusable} of {len(items)} item(s) for {ref} have no usable due date"
    if unusable == len(items):
        raise PortalChanged(f"API {HOMEWORK_ENDPOINT}: {found}")
    log.warning(f"PORTAL_CHANGED {HOMEWORK_ENDPOINT}: {found} and were skipped")


def _homework(rt: Runtime, login: str, reading: Reading) -> list[Homework] | None:
    """The assignments, cached; None when the account has no such feature (403/404).

    A 200 without the list raises: it must not pass for "no homework".
    """

    def load() -> list[Homework] | None:
        try:
            data = api_get(rt, login, HOMEWORK_ENDPOINT)
        except FeatureUnavailable as e:
            _log_unavailable_once(rt, login, HOMEWORK_ENDPOINT, e)
            return None
        if HOMEWORK_ENDPOINT not in data:
            raise PortalChanged(f"API {HOMEWORK_ENDPOINT}: the list is missing")
        items: list[JsonObject] = data[HOMEWORK_ENDPOINT]
        ref = child_ref(rt.settings, login)
        log.info(f"Fetched {len(items)} {HOMEWORK_ENDPOINT} for {ref}")
        _check_due_dates(items, ref)
        window = _window(rt.settings)
        margin = timedelta(seconds=MAX_STALE_SECONDS, days=1)
        return parse_homework(items, Window(window.start, window.end + margin))

    return reading.get((login, HOMEWORK_ENDPOINT), rt.settings.cache_ttl, load)


def _homework_event(
    homework: Homework,
    lookups: Lookups,
    login: str,
    settings: Settings,
    words: Labels,
) -> ICalEvent:
    subject = lookups.subjects.get(homework.subject_id, "")
    teacher = lookups.users.get(homework.teacher_id, "")
    title = " - ".join(part for part in (subject, homework.topic) if part)

    ev = ICalEvent()
    ev.add("uid", event_uid(settings, login, "homework", homework.id))
    ev.add("summary", f"[{words.homework}] {title}".rstrip())
    ev.add("dtstart", homework.due)
    desc_parts = [homework.text] if homework.text else []
    if teacher:
        desc_parts.append(f"{words.teacher}: {teacher}")
    if desc_parts:
        ev.add("description", "\n".join(desc_parts))
    return ev


def _unavailable_notice(login: str, settings: Settings, words: Labels) -> ICalEvent:
    """The empty state: one event, today, so that the reader sees why nothing else is there."""
    ev = ICalEvent()
    ev.add("uid", event_uid(settings, login, "homework-notice", 0))
    ev.add("summary", words.notice_title)
    ev.add("dtstart", datetime.now(settings.tz).date())
    ev.add("description", words.notice_text)
    return ev


def _wanted_homework(
    assignments: list[Homework], lookups: Lookups, feed_filter: FeedFilter
) -> list[Homework]:
    """The assignments the subjects filter lets through.

    One without a known subject is always kept: hiding homework is worse than showing too much.
    When the subject names could not be loaded, the build fails rather than guess.
    """
    if feed_filter.subjects is None:
        return assignments
    if not lookups.subjects and any(x.subject_id for x in assignments):
        raise LookupError("no subject names to filter by")
    return [
        x
        for x in assignments
        if x.subject_id not in lookups.subjects
        or feed_filter.wants_subject(lookups.subjects[x.subject_id])
    ]


def _with_lesson_subject(
    homework: Homework, by_lesson: Table[int], subjects: Names
) -> Homework:
    """`homework` with the subject of its lesson, when it names none itself.

    Only a subject that has a name is taken over, so the subjects filter never fails or hides an
    assignment because a lookup did.
    """
    if homework.subject_id is not None:
        return homework
    subject_id = by_lesson.get(homework.lesson_id)
    if subject_id not in subjects:
        return homework
    return replace(homework, subject_id=subject_id)


def _log_unnamed(ref: str, named: list[Homework], by_lesson: Table[int]) -> None:
    """Count the assignments left without a subject, by the lookup that did not give one."""
    lesson_ids = [
        x.lesson_id for x in named if x.subject_id is None and x.lesson_id is not None
    ]
    no_lesson = sum(i not in by_lesson for i in lesson_ids)
    no_name = len(lesson_ids) - no_lesson
    for count, lookup in ((no_lesson, "Lessons"), (no_name, "Subjects")):
        if count:
            log.warning(
                f"{count} assignment(s) of {ref} are shown without a subject: "
                f"the {lookup} lookup did not give one"
            )


def _with_subjects(
    rt: Runtime, login: str, reading: Reading, assignments: list[Homework]
) -> tuple[list[Homework], Lookups]:
    """The name tables, and the assignments with the subjects their lessons stand for."""
    lookups = get_lookups(rt, login, reading, categories=False)
    lesson_ids = [
        x.lesson_id
        for x in assignments
        if x.subject_id is None and x.lesson_id is not None
    ]
    by_lesson = lesson_subjects(rt, login, reading, lesson_ids) if lesson_ids else {}
    subject_ids = [x.subject_id for x in assignments]
    subject_ids += [by_lesson.get(i) for i in lesson_ids]
    lookups = complete_lookups(rt, login, reading, lookups, subject_ids=subject_ids)
    named = [_with_lesson_subject(x, by_lesson, lookups.subjects) for x in assignments]
    _log_unnamed(child_ref(rt.settings, login), named, by_lesson)
    return named, lookups


def _homework_events(
    rt: Runtime, login: str, reading: Reading, feed_filter: FeedFilter
) -> list[ICalEvent]:
    settings = rt.settings
    words = _words(settings, feed_filter)
    assignments = _homework(rt, login, reading)
    if assignments is None:
        return [_unavailable_notice(login, settings, words)]
    window = _window(settings)
    in_window = [x for x in assignments if window.contains(x.due)]
    named, lookups = _with_subjects(rt, login, reading, in_window)
    events = [
        _homework_event(x, lookups, login, settings, words)
        for x in _wanted_homework(named, lookups, feed_filter)
    ]
    reminder = feed_filter.reminder
    if reminder is None:
        return events
    return [
        add_reminder(event, reminder.days_before, reminder.at, settings.tz)
        for event in events
    ]


def build_homework_ics(
    rt: Runtime, login: str, reading: Reading, feed_filter: FeedFilter
) -> bytes:
    child_name = rt.state.children[login].name
    events = _homework_events(rt, login, reading, feed_filter)
    title = _words(rt.settings, feed_filter).homework_calendar
    cal = new_calendar(title, child_name, rt.settings.tz)
    for event in events:
        cal.add_component(event)
    return to_ics(cal, reading.newest)


def get_homework_ics(
    rt: Runtime, login: str, reading: Reading, feed_filter: FeedFilter
) -> bytes:
    return _cached(
        rt, login, "homework", build_homework_ics, reading, feed_filter=feed_filter
    )


# ---------------------------------------------------------------------------
# iCal builder (timetable)
# ---------------------------------------------------------------------------


def _lesson_event(
    lesson: Lesson, uid: str, settings: Settings, words: Labels
) -> ICalEvent:
    ev = ICalEvent()
    ev.add("uid", uid)
    summary = lesson.subject
    if lesson.substitution:
        summary = f"[{words.substitution}] {lesson.subject}"
    if lesson.cancelled:
        # The label stays with `strike` too: not every calendar app shows STATUS.
        summary = f"[{words.cancelled}] {lesson.subject}"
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


def _week(rt: Runtime, login: str, reading: Reading, week_str: str) -> list[Lesson]:
    def load() -> list[Lesson]:
        lessons = _fetch_week(rt, login, week_str)
        ref = child_ref(rt.settings, login)
        log.info(f"Fetched {len(lessons)} lessons of week {week_str} for {ref}")
        return lessons

    key = (login, f"Timetables?weekStart={week_str}")
    return reading.get(key, rt.settings.cache_ttl, load)


def build_ics(
    rt: Runtime, login: str, reading: Reading, feed_filter: FeedFilter
) -> bytes:
    child_name = rt.state.children[login].name
    settings = rt.settings

    today = datetime.now(settings.tz).date()
    monday = today - timedelta(days=today.weekday())

    # Subject and teacher names are embedded directly in the timetable response
    lessons: list[Lesson] = []
    for week_offset in range(settings.weeks_ahead):
        week_monday = monday + timedelta(weeks=week_offset)
        week_str = week_monday.strftime("%Y-%m-%d")
        lessons.extend(_week(rt, login, reading, week_str))

    words = _words(settings, feed_filter)
    cal = new_calendar(words.timetable_calendar, child_name, settings.tz)
    uids = lesson_uids(lessons, settings, login)
    # UIDs come from the whole timetable, so a filter never changes them.
    for lesson, uid in zip(lessons, uids, strict=True):
        if lesson.cancelled and feed_filter.cancelled == HIDE:
            continue
        if not feed_filter.wants_subject(lesson.subject):
            continue
        event = _lesson_event(lesson, uid, settings, words)
        if lesson.cancelled and feed_filter.cancelled == STRIKE:
            event.add("status", "CANCELLED")
        cal.add_component(event)
    return to_ics(cal, reading.newest)


def get_ics(
    rt: Runtime, login: str, reading: Reading, feed_filter: FeedFilter
) -> bytes:
    return _cached(rt, login, "calendar", build_ics, reading, feed_filter=feed_filter)
