"""The two iCalendar feeds: the timetable and the events (exams, conferences, free days)."""

import logging
from datetime import datetime, timedelta

from icalendar import Calendar
from icalendar import Event as ICalEvent

from school_ical_pl.api import api_get, get_lookups
from school_ical_pl.portal import Runtime, get_api_token

log = logging.getLogger(__name__)


def build_events_ics(rt: Runtime, login):
    api_token = get_api_token(rt, login)
    child_name = rt.state["children"][login]["name"]
    lookups = get_lookups(rt, login)

    cal = Calendar()
    cal.add(
        "prodid", f"-//Librus Synergia Events//{child_name}//{rt.settings.uid_domain}//"
    )
    cal.add("version", "2.0")
    cal.add("X-WR-CALNAME", f"Synergia Wydarzenia - {child_name}")
    cal.add("NAME", f"Synergia Wydarzenia - {child_name}")
    cal.add("X-WR-TIMEZONE", "Europe/Warsaw")
    cal.add("CALSCALE", "GREGORIAN")
    cal.add("METHOD", "PUBLISH")

    today = datetime.now(rt.settings.tz).date()

    # --- 1. HomeWorks (exams, quizzes, projects, etc.) ---
    try:
        hw_data = api_get(api_token, "HomeWorks")
        homeworks = hw_data.get("HomeWorks", [])
        log.info(f"Fetched {len(homeworks)} HomeWorks for {child_name}")
    except Exception as e:
        log.warning(f"HomeWorks fetch failed for {child_name}: {e}", exc_info=True)
        homeworks = []

    for hw in homeworks:
        hw_date_str = hw.get("Date", "")
        if not hw_date_str:
            continue
        try:
            hw_date = (
                datetime.strptime(hw_date_str, "%Y-%m-%d")
                .replace(tzinfo=rt.settings.tz)
                .date()
            )
        except ValueError:
            continue
        # Only include events from 2 weeks ago up to WEEKS_AHEAD into the future
        if hw_date < today - timedelta(weeks=2) or hw_date > today + timedelta(
            weeks=rt.settings.weeks_ahead
        ):
            continue

        hw_id = hw.get("Id", 0)
        content = hw.get("Content", "").strip()
        cat_id = (hw.get("Category") or {}).get("Id")
        cat_name = lookups["hw_categories"].get(cat_id, "Wydarzenie")
        subj_id = (hw.get("Subject") or {}).get("Id")
        subj_name = lookups["subjects"].get(subj_id, "")
        teacher_id = (hw.get("CreatedBy") or {}).get("Id")
        teacher = lookups["users"].get(teacher_id, "")
        lesson_no = hw.get("LessonNo")
        time_from = hw.get("TimeFrom", "")

        # Build summary: [Category] Subject - Content
        summary_parts = [f"[{cat_name}]"]
        if subj_name:
            summary_parts.append(subj_name)
        if content:
            summary_parts.append(f"- {content}")
        summary = " ".join(summary_parts)

        ev = ICalEvent()
        ev.add("uid", f"librus-event-{login}-{hw_id}@{rt.settings.uid_domain}")
        ev.add("summary", summary)

        # If we have a specific time, create a timed event; otherwise all-day
        if time_from:
            try:
                dt_start = datetime.strptime(
                    f"{hw_date_str} {time_from}", "%Y-%m-%d %H:%M"
                ).replace(tzinfo=rt.settings.tz)
                ev.add("dtstart", dt_start)
                ev.add("dtend", dt_start + timedelta(minutes=45))
            except ValueError:
                ev.add("dtstart", hw_date)
        else:
            ev.add("dtstart", hw_date)

        desc_parts = []
        if content:
            desc_parts.append(content)
        if teacher:
            desc_parts.append(f"Nauczyciel: {teacher}")
        if cat_name:
            desc_parts.append(f"Typ: {cat_name}")
        if lesson_no:
            desc_parts.append(f"Lekcja nr: {lesson_no}")
        if desc_parts:
            ev.add("description", "\n".join(desc_parts))

        cal.add_component(ev)

    # --- 2. ParentTeacherConferences ---
    try:
        ptc_data = api_get(api_token, "ParentTeacherConferences")
        conferences = ptc_data.get("ParentTeacherConferences", [])
        log.info(
            f"Fetched {len(conferences)} ParentTeacherConferences for {child_name}"
        )
    except Exception as e:
        log.warning(
            f"ParentTeacherConferences fetch failed for {child_name}: {e}",
            exc_info=True,
        )
        conferences = []

    for ptc in conferences:
        ptc_date_str = ptc.get("Date", "")
        if not ptc_date_str:
            continue
        try:
            ptc_date = (
                datetime.strptime(ptc_date_str, "%Y-%m-%d")
                .replace(tzinfo=rt.settings.tz)
                .date()
            )
        except ValueError:
            continue
        if ptc_date < today - timedelta(weeks=2) or ptc_date > today + timedelta(
            weeks=rt.settings.weeks_ahead
        ):
            continue

        ptc_id = ptc.get("Id", 0)
        topic = ptc.get("Topic", "Zebranie z rodzicami")
        ptc_time = ptc.get("Time", "")
        teacher_id = (ptc.get("Teacher") or {}).get("Id")
        teacher = lookups["users"].get(teacher_id, "")

        ev = ICalEvent()
        ev.add("uid", f"librus-ptc-{login}-{ptc_id}@{rt.settings.uid_domain}")
        ev.add("summary", f"[Zebranie] {topic}")

        if ptc_time and ptc_time != "00:00:00":
            try:
                time_str = ptc_time[:5]  # HH:MM from HH:MM:SS
                dt_start = datetime.strptime(
                    f"{ptc_date_str} {time_str}", "%Y-%m-%d %H:%M"
                ).replace(tzinfo=rt.settings.tz)
                ev.add("dtstart", dt_start)
                ev.add("dtend", dt_start + timedelta(hours=1))
            except ValueError:
                ev.add("dtstart", ptc_date)
        else:
            ev.add("dtstart", ptc_date)

        desc_parts = [topic]
        if teacher:
            desc_parts.append(f"Nauczyciel: {teacher}")
        ev.add("description", "\n".join(desc_parts))
        cal.add_component(ev)

    # --- 3. SchoolFreeDays ---
    try:
        sfd_data = api_get(api_token, "SchoolFreeDays")
        free_days = sfd_data.get("SchoolFreeDays", [])
        log.info(f"Fetched {len(free_days)} SchoolFreeDays for {child_name}")
    except Exception as e:
        log.warning(f"SchoolFreeDays fetch failed for {child_name}: {e}", exc_info=True)
        free_days = []

    for fd in free_days:
        fd_from_str = fd.get("DateFrom", "")
        fd_to_str = fd.get("DateTo", fd_from_str)
        fd_name = fd.get("Name", "Dzień wolny")
        fd_id = fd.get("Id", 0)
        if not fd_from_str:
            continue
        try:
            fd_from = (
                datetime.strptime(fd_from_str, "%Y-%m-%d")
                .replace(tzinfo=rt.settings.tz)
                .date()
            )
            fd_to = (
                datetime.strptime(fd_to_str, "%Y-%m-%d")
                .replace(tzinfo=rt.settings.tz)
                .date()
            )
        except ValueError:
            continue
        # Include free days that overlap with our date window
        window_start = today - timedelta(weeks=2)
        window_end = today + timedelta(weeks=rt.settings.weeks_ahead)
        if fd_to < window_start or fd_from > window_end:
            continue

        ev = ICalEvent()
        ev.add("uid", f"librus-freeday-{login}-{fd_id}@{rt.settings.uid_domain}")
        ev.add("summary", f"[Wolne] {fd_name}")
        ev.add("dtstart", fd_from)
        # iCal all-day events: DTEND is exclusive, so add 1 day
        ev.add("dtend", fd_to + timedelta(days=1))
        ev.add("description", fd_name)
        cal.add_component(ev)

    return cal.to_ical()


def get_cached_events_ics(rt: Runtime, login):
    if login not in rt.state["event_caches"]:
        rt.state["event_caches"][login] = {"ics": None, "ts": 0.0}
    cache = rt.state["event_caches"][login]
    now = rt.clock()
    if cache["ics"] is None or (now - cache["ts"]) > rt.settings.cache_ttl:
        cache["ics"] = build_events_ics(rt, login)
        cache["ts"] = now
        log.info(f"Events cache updated for {rt.state['children'][login]['name']}")
    return cache["ics"]


# ---------------------------------------------------------------------------
# iCal builder (timetable)
# ---------------------------------------------------------------------------


def build_ics(rt: Runtime, login):
    api_token = get_api_token(rt, login)
    child_name = rt.state["children"][login]["name"]

    # Subject and teacher names are embedded directly in the timetable response
    cal = Calendar()
    cal.add("prodid", f"-//Librus Synergia//{child_name}//{rt.settings.uid_domain}//")
    cal.add("version", "2.0")
    cal.add("X-WR-CALNAME", f"Synergia - {child_name}")
    cal.add("NAME", f"Synergia - {child_name}")
    cal.add("X-WR-TIMEZONE", "Europe/Warsaw")
    cal.add("CALSCALE", "GREGORIAN")
    cal.add("METHOD", "PUBLISH")

    today = datetime.now(rt.settings.tz).date()
    monday = today - timedelta(days=today.weekday())

    for week_offset in range(rt.settings.weeks_ahead):
        week_monday = monday + timedelta(weeks=week_offset)
        week_str = week_monday.strftime("%Y-%m-%d")
        try:
            timetable = api_get(api_token, f"Timetables?weekStart={week_str}")[
                "Timetable"
            ]
        except Exception as e:
            log.warning(
                f"Timetable week+{week_offset} failed for {child_name}: {e}",
                exc_info=True,
            )
            continue

        for date_str, day_slots in timetable.items():
            for slot in day_slots:
                for lesson in slot:
                    if lesson.get("IsCanceled"):
                        continue
                    hour_from = lesson.get("HourFrom", "")
                    hour_to = lesson.get("HourTo", "")
                    if not hour_from or not hour_to:
                        continue

                    subj_name = (lesson.get("Subject") or {}).get("Name", "?")
                    teacher_obj = lesson.get("Teacher") or {}
                    teacher = f"{teacher_obj.get('FirstName', '')} {teacher_obj.get('LastName', '')}".strip()
                    lesson_no = lesson.get("LessonNo", 0)

                    ev = ICalEvent()
                    ev.add(
                        "uid",
                        f"librus-{login}-{date_str}-{lesson_no}@{rt.settings.uid_domain}",
                    )
                    summary = (
                        f"[Zastępstwo] {subj_name}"
                        if lesson.get("IsSubstitutionClass")
                        else subj_name
                    )
                    ev.add("summary", summary)
                    ev.add(
                        "dtstart",
                        datetime.strptime(
                            f"{date_str} {hour_from}", "%Y-%m-%d %H:%M"
                        ).replace(tzinfo=rt.settings.tz),
                    )
                    ev.add(
                        "dtend",
                        datetime.strptime(
                            f"{date_str} {hour_to}", "%Y-%m-%d %H:%M"
                        ).replace(tzinfo=rt.settings.tz),
                    )
                    if teacher:
                        ev.add("description", teacher)
                    cal.add_component(ev)

    return cal.to_ical()


def get_cached_ics(rt: Runtime, login):
    if login not in rt.state["caches"]:
        rt.state["caches"][login] = {"ics": None, "ts": 0.0}
    cache = rt.state["caches"][login]
    now = rt.clock()
    if cache["ics"] is None or (now - cache["ts"]) > rt.settings.cache_ttl:
        cache["ics"] = build_ics(rt, login)
        cache["ts"] = now
        log.info(f"Cache updated for {rt.state['children'][login]['name']}")
    return cache["ics"]
