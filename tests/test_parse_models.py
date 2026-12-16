"""Unit tests for parse.py and models.py: the JSON to model step, on its own.

The goldens already pin the whole feeds; these pin the edges the feeds do not reach one by one.
"""

from datetime import date

import pytest

from school_ical_pl.models import Window
from school_ical_pl.parse import (
    parse_day,
    parse_exams,
    parse_free_days,
    parse_hw_categories,
    parse_meetings,
    parse_subjects,
    parse_timetable,
    parse_users,
)

WINDOW = Window(start=date(2026, 3, 2), end=date(2026, 3, 29))


def test_window_contains_is_inclusive_at_both_ends():
    assert WINDOW.contains(date(2026, 3, 2))
    assert WINDOW.contains(date(2026, 3, 29))
    assert not WINDOW.contains(date(2026, 3, 1))
    assert not WINDOW.contains(date(2026, 3, 30))


@pytest.mark.parametrize(
    ("first", "last", "expected"),
    [
        (date(2026, 2, 20), date(2026, 3, 2), True),  # touches the start
        (date(2026, 3, 29), date(2026, 4, 5), True),  # touches the end
        (date(2026, 2, 1), date(2026, 5, 1), True),  # spans the whole window
        (date(2026, 2, 20), date(2026, 3, 1), False),
        (date(2026, 3, 30), date(2026, 4, 5), False),
    ],
)
def test_window_overlaps(first, last, expected):
    assert WINDOW.overlaps(first, last) is expected


def test_parse_day_returns_none_for_a_bad_string_and_raises_for_other_types():
    assert parse_day("2026-03-05") == date(2026, 3, 5)
    assert parse_day("05.03.2026") is None
    with pytest.raises(TypeError):
        parse_day(None)


def test_parse_exams_skips_empty_bad_and_out_of_window_dates_and_fills_defaults():
    exams = parse_exams(
        [
            {"Id": 1, "Date": ""},
            {"Id": 2, "Date": "nonsense"},
            {"Id": 3, "Date": "2026-04-01"},
            {"Date": "2026-03-05"},
            {
                "Id": 5,
                "Date": "2026-03-06",
                "Content": "  Sprawdzian  ",
                "Category": {"Id": 7},
                "Subject": {"Id": 8},
                "CreatedBy": {"Id": 9},
                "LessonNo": 3,
                "TimeFrom": "08:00",
            },
        ],
        WINDOW,
    )
    assert [e.id for e in exams] == [0, 5]
    bare, full = exams
    assert (bare.content, bare.category_id, bare.subject_id, bare.teacher_id) == (
        "",
        None,
        None,
        None,
    )
    assert (bare.lesson_no, bare.time_from) == (None, "")
    assert (full.content, full.category_id, full.subject_id, full.teacher_id) == (
        "Sprawdzian",
        7,
        8,
        9,
    )
    assert (full.day, full.lesson_no, full.time_from) == (
        date(2026, 3, 6),
        3,
        "08:00",
    )


def test_parse_exams_treats_null_nested_objects_as_missing():
    (exam,) = parse_exams(
        [{"Date": "2026-03-05", "Category": None, "Subject": None, "CreatedBy": None}],
        WINDOW,
    )
    assert (exam.category_id, exam.subject_id, exam.teacher_id) == (None, None, None)


def test_a_malformed_item_outside_the_window_is_skipped_before_its_fields_are_read():
    assert parse_exams([{"Date": "2026-04-01", "Content": None}], WINDOW) == []


def test_parse_meetings_defaults_and_window():
    meetings = parse_meetings(
        [
            {"Date": ""},
            {"Date": "x"},
            {"Date": "2026-05-01"},
            {"Date": "2026-03-10"},
            {
                "Id": 4,
                "Date": "2026-03-11",
                "Topic": "T",
                "Time": "17:00",
                "Teacher": {"Id": 2},
            },
        ],
        WINDOW,
    )
    assert [m.id for m in meetings] == [0, 4]
    assert (meetings[0].topic, meetings[0].time, meetings[0].teacher_id) == (
        "Zebranie z rodzicami",
        "",
        None,
    )
    assert (meetings[1].topic, meetings[1].time, meetings[1].teacher_id) == (
        "T",
        "17:00",
        2,
    )


def test_parse_free_days_overlap_and_default_end_date():
    free_days = parse_free_days(
        [
            {"Id": 1},  # no DateFrom
            {"Id": 2, "DateFrom": "bad"},
            {"Id": 3, "DateFrom": "2026-03-05", "DateTo": "bad"},
            {"Id": 4, "DateFrom": "2026-05-01"},  # DateTo defaults to DateFrom, outside
            {
                "Id": 5,
                "DateFrom": "2026-02-20",
                "DateTo": "2026-03-02",
                "Name": "Ferie",
            },
            {"Id": 6, "DateFrom": "2026-03-05"},
        ],
        WINDOW,
    )
    assert [f.id for f in free_days] == [5, 6]
    assert free_days[0].name == "Ferie"
    assert free_days[1].name == "Dzień wolny"
    assert free_days[1].date_from == free_days[1].date_to == date(2026, 3, 5)


def test_parse_free_days_with_a_null_end_date_still_raises():
    with pytest.raises(TypeError):
        parse_free_days([{"DateFrom": "2026-03-05", "DateTo": None}], WINDOW)


def test_parse_timetable_marks_cancelled_skips_untimed_and_keeps_the_date_key():
    lessons = parse_timetable(
        {
            "2026-03-05": [
                [
                    {"IsCanceled": True, "HourFrom": "08:00", "HourTo": "08:45"},
                    {"HourFrom": "", "HourTo": "08:45"},
                    {"HourFrom": "08:00", "HourTo": ""},
                    {
                        "HourFrom": "09:00",
                        "HourTo": "09:45",
                        "Subject": {"Name": "Matematyka"},
                        "Teacher": {"FirstName": "Anna", "LastName": "Nowak"},
                        "LessonNo": 2,
                        "IsSubstitutionClass": 1,
                    },
                ],
                [{"HourFrom": "10:00", "HourTo": "10:45"}],
            ],
        }
    )
    assert [lesson.cancelled for lesson in lessons] == [True, False, False]
    _, first, bare = lessons
    assert first.date_key == "2026-03-05"
    assert (first.subject, first.teacher, first.number, first.substitution) == (
        "Matematyka",
        "Anna Nowak",
        2,
        True,
    )
    assert (bare.subject, bare.teacher, bare.number, bare.substitution) == (
        "?",
        "",
        0,
        False,
    )


def test_lookup_parsers_fill_defaults_and_key_by_id():
    assert parse_subjects({"Subjects": [{"Id": 1, "Name": "Fizyka"}, {"Id": 2}]}) == {
        1: "Fizyka",
        2: "?",
    }
    assert parse_users({"Users": [{"Id": 1, "FirstName": "A"}, {"Id": 2}]}) == {
        1: "A",
        2: "",
    }
    assert parse_hw_categories(
        {"Categories": [{"Id": 1, "Name": "Sprawdzian"}, {"Id": 2}]}
    ) == {
        1: "Sprawdzian",
        2: "?",
    }
    assert parse_subjects({}) == parse_users({}) == parse_hw_categories({}) == {}
