"""The words the feeds add, in Polish and English (AC6.2).

What Librus sends is never translated: subjects, teachers, topics, contents and the names of free
days. A homework category is one of those too, except that in English an exam or a quiz is called by
that word.
"""

from dataclasses import dataclass

PL, EN = "pl", "en"
LANGUAGES = (PL, EN)


@dataclass(frozen=True)
class Labels:
    timetable_calendar: str
    events_calendar: str
    homework_calendar: str
    cancelled: str
    substitution: str
    meeting: str
    free_day: str
    homework: str
    event: str  # an entry whose category has no name
    exam: str | None  # None: the category's own name
    quiz: str | None
    teacher: str
    entry_type: str
    lesson_number: str
    meeting_topic: str  # a meeting that has none
    free_day_name: str  # a free day that has none
    notice_title: str
    notice_text: str


_LABELS = {
    PL: Labels(
        timetable_calendar="Synergia",
        events_calendar="Synergia Wydarzenia",
        homework_calendar="Synergia Zadania",
        cancelled="Odwołane",
        substitution="Zastępstwo",
        meeting="Zebranie",
        free_day="Wolne",
        homework="Zadanie",
        event="Wydarzenie",
        exam=None,
        quiz=None,
        teacher="Nauczyciel",
        entry_type="Typ",
        lesson_number="Lekcja nr",
        meeting_topic="Zebranie z rodzicami",
        free_day_name="Dzień wolny",
        notice_title="[Zadania] Zadania domowe są niedostępne",
        notice_text=(
            "Librus nie udostępnia listy zadań domowych dla tego konta (może to być płatny "
            "dodatek). Pozostałe kalendarze działają normalnie."
        ),
    ),
    EN: Labels(
        timetable_calendar="Synergia",
        events_calendar="Synergia Events",
        homework_calendar="Synergia Homework",
        cancelled="Cancelled",
        substitution="Substitute",
        meeting="Meeting",
        free_day="Day off",
        homework="Homework",
        event="Event",
        exam="Exam",
        quiz="Quiz",
        teacher="Teacher",
        entry_type="Type",
        lesson_number="Lesson",
        meeting_topic="Parent-teacher meeting",
        free_day_name="Day off",
        notice_title="[Homework] Homework is not available",
        notice_text=(
            "Librus does not give a homework list for this account (it may be a paid add-on). "
            "The other calendars work as usual."
        ),
    ),
}


def labels(language: str) -> Labels:
    """The labels of a language in `LANGUAGES`."""
    return _LABELS[language]
