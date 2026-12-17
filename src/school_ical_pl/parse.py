"""JSON from the Librus API to models.

Each function mirrors, step for step, what the feed builders used to do with the raw dicts: the same
defaults, the same items skipped (no date, unparsable date, outside the window), and no coercion.
A malformed item that used to raise still raises here; handling that is a later task.
"""

import hashlib
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from school_ical_pl.models import (
    Exam,
    FreeDay,
    Homework,
    JsonObject,
    Lesson,
    Meeting,
    Window,
)

DATE_FORMAT = "%Y-%m-%d"
# The homework endpoint has not been seen live, so a time after the date is accepted too.
DUE_FORMATS = (DATE_FORMAT, f"{DATE_FORMAT} %H:%M:%S")


def parse_day(value: Any) -> date | None:
    """A `YYYY-MM-DD` string as a date, or None when it does not parse (other types still raise)."""
    try:
        return datetime.strptime(value, DATE_FORMAT).date()
    except ValueError:
        return None


def _newlines(value: Any) -> Any:
    """`value`, if it is text, with CRLF and a lone CR as LF.

    icalendar writes a lone CR through as it is, which breaks the line it is on.
    """
    if not isinstance(value, str):
        return value
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _full_name(person: JsonObject) -> str:
    name = f"{person.get('FirstName', '')} {person.get('LastName', '')}".strip()
    return str(_newlines(name))


def due_day(item: JsonObject) -> date | None:
    """An assignment's `DueDate`, or None when it has no usable one."""
    value = item.get("DueDate")
    if not isinstance(value, str):
        return None
    for date_format in DUE_FORMATS:
        try:
            return datetime.strptime(value, date_format).date()
        except ValueError:
            continue
    return None


def parse_exams(items: Iterable[JsonObject], window: Window) -> list[Exam]:
    exams: list[Exam] = []
    for hw in items:
        raw_date = hw.get("Date", "")
        if not raw_date:
            continue
        day = parse_day(raw_date)
        if day is None or not window.contains(day):
            continue
        exams.append(
            Exam(
                id=hw.get("Id", 0),
                day=day,
                content=_newlines(hw.get("Content", "").strip()),
                category_id=(hw.get("Category") or {}).get("Id"),
                subject_id=(hw.get("Subject") or {}).get("Id"),
                teacher_id=(hw.get("CreatedBy") or {}).get("Id"),
                lesson_no=hw.get("LessonNo"),
                time_from=hw.get("TimeFrom", ""),
            )
        )
    return exams


def _content_id(*parts: object) -> str:
    """An id for an assignment that has none: the same for as long as its content is."""
    content = "\0".join(map(str, parts))
    return "h" + hashlib.sha1(content.encode(), usedforsecurity=False).hexdigest()[:16]


def _ref_id(item: JsonObject, key: str) -> int | None:
    """The id in an `{Id, Url}` reference; None for anything else."""
    ref = item.get(key)
    value = ref.get("Id") if isinstance(ref, dict) else None
    return value if isinstance(value, int) else None


def parse_homework(items: Iterable[JsonObject], window: Window) -> list[Homework]:
    """The assignments due inside the window. Every field but the due date may be missing or null.
    A live answer (seen once) named a lesson and no subject.
    """
    assignments: list[Homework] = []
    repeats: Counter[str] = Counter()
    for item in items:
        due = due_day(item)
        if due is None or not window.contains(due):
            continue
        topic = _newlines(str(item.get("Topic") or "").strip())
        text = _newlines(str(item.get("Text") or "").strip())
        subject_id = (item.get("Subject") or {}).get("Id")
        teacher_id = (item.get("Teacher") or {}).get("Id")
        lesson_id = _ref_id(item, "Lesson")
        item_id = item.get("Id")
        if item_id is None:
            item_id = _content_id(due, topic, text, subject_id, teacher_id, lesson_id)
            repeats[item_id] += 1
            if repeats[item_id] > 1:  # nothing else tells the two apart
                item_id = f"{item_id}-{repeats[item_id]}"
        assignments.append(
            Homework(
                id=item_id,
                due=due,
                topic=topic,
                text=text,
                subject_id=subject_id,
                teacher_id=teacher_id,
                lesson_id=lesson_id,
            )
        )
    return assignments


def parse_meetings(items: Iterable[JsonObject], window: Window) -> list[Meeting]:
    meetings: list[Meeting] = []
    for ptc in items:
        raw_date = ptc.get("Date", "")
        if not raw_date:
            continue
        day = parse_day(raw_date)
        if day is None or not window.contains(day):
            continue
        meetings.append(
            Meeting(
                id=ptc.get("Id", 0),
                day=day,
                topic=_newlines(ptc.get("Topic")),
                time=ptc.get("Time", ""),
                teacher_id=(ptc.get("Teacher") or {}).get("Id"),
            )
        )
    return meetings


def parse_free_days(items: Iterable[JsonObject], window: Window) -> list[FreeDay]:
    free_days: list[FreeDay] = []
    for fd in items:
        raw_from = fd.get("DateFrom", "")
        raw_to = fd.get("DateTo", raw_from)
        name = _newlines(fd.get("Name"))
        free_id = fd.get("Id", 0)
        if not raw_from:
            continue
        date_from = parse_day(raw_from)
        if date_from is None:
            continue
        date_to = parse_day(raw_to)
        if date_to is None or not window.overlaps(date_from, date_to):
            continue
        free_days.append(
            FreeDay(id=free_id, date_from=date_from, date_to=date_to, name=name)
        )
    return free_days


def parse_timetable(timetable: JsonObject) -> list[Lesson]:
    """The lessons of one week that have both times set, cancelled ones included and marked."""
    lessons: list[Lesson] = []
    for date_key, day_slots in timetable.items():
        for slot in day_slots:
            for lesson in slot:
                hour_from = lesson.get("HourFrom", "")
                hour_to = lesson.get("HourTo", "")
                if not hour_from or not hour_to:
                    continue
                teacher_obj = lesson.get("Teacher") or {}
                subject_obj = lesson.get("Subject") or {}
                lessons.append(
                    Lesson(
                        date_key=date_key,
                        hour_from=hour_from,
                        hour_to=hour_to,
                        subject=_newlines(subject_obj.get("Name", "?")),
                        teacher=_full_name(teacher_obj),
                        number=lesson.get("LessonNo", 0),
                        substitution=bool(lesson.get("IsSubstitutionClass")),
                        subject_id=subject_obj.get("Id"),
                        teacher_id=teacher_obj.get("Id"),
                        cancelled=bool(lesson.get("IsCanceled")),
                    )
                )
    return lessons


def parse_subjects(data: JsonObject) -> dict[int | None, str]:
    return {s["Id"]: _newlines(s.get("Name", "?")) for s in data.get("Subjects", [])}


def parse_lesson_subjects(data: JsonObject) -> dict[int | None, int]:
    """Lesson id -> subject id (`Lessons`), for the entries that have both."""
    entries = (x for x in data.get("Lessons") or [] if isinstance(x, dict))
    pairs = ((_ref_id({"Lesson": x}, "Lesson"), _ref_id(x, "Subject")) for x in entries)
    return {
        lesson: subject
        for lesson, subject in pairs
        if lesson is not None and subject is not None
    }


def parse_users(data: JsonObject) -> dict[int | None, str]:
    return {u["Id"]: _full_name(u) for u in data.get("Users", [])}


def parse_hw_categories(data: JsonObject) -> dict[int | None, str]:
    return {c["Id"]: _newlines(c.get("Name", "?")) for c in data.get("Categories", [])}
