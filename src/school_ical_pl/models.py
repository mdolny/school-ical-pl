"""Typed models: what the rest of the code works with after the Librus JSON has been parsed.

They are plain dataclasses with no behaviour beyond date-window checks. `parse.py` builds them.
Values the API sends are not coerced (an id stays whatever the JSON had), so behaviour matches
the code before the models existed.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass
class Child:
    """One child account. The API token is a secret, so it stays out of `repr`."""

    name: str
    api_token: str | None = field(default=None, repr=False)
    api_token_ts: float | None = (
        None  # None until the first token; not 0.0, which a young monotonic clock would read as fresh
    )


@dataclass(frozen=True)
class Window:
    """The days a feed covers: from two weeks ago up to `weeks_ahead` weeks from today."""

    start: date
    end: date

    def contains(self, day: date) -> bool:
        return self.start <= day <= self.end

    def overlaps(self, first: date, last: date) -> bool:
        return not (last < self.start or first > self.end)


@dataclass(frozen=True)
class Exam:
    """A HomeWorks entry (exam, quiz, project, ...) with a date inside the window."""

    id: int
    day: date
    content: str
    category_id: int | None
    subject_id: int | None
    teacher_id: int | None
    lesson_no: int | None
    time_from: str


@dataclass(frozen=True)
class Homework:
    """An assignment (HomeWorkAssignments) whose due date is inside the window."""

    id: int | str  # str: made from the content, for an item without one
    due: date
    topic: str
    text: str
    subject_id: int | None  # the answer may not name a subject
    teacher_id: int | None
    lesson_id: int | None = None  # what stands for the subject in the live answer


@dataclass(frozen=True)
class Meeting:
    """A parent-teacher conference with a date inside the window."""

    id: int
    day: date
    topic: str | None  # None: the feed names it
    time: str
    teacher_id: int | None


@dataclass(frozen=True)
class FreeDay:
    """A school free day (one or more days) that overlaps the window."""

    id: int
    date_from: date
    date_to: date
    name: str | None  # None: the feed names it


@dataclass(frozen=True)
class Lesson:
    """One timetable lesson that has start and end times.

    `date_key` is the date string exactly as the API sent it: it goes into the UID unchanged.
    """

    date_key: str
    hour_from: str
    hour_to: str
    subject: str
    teacher: str
    number: int
    substitution: bool
    # The two ids tell apart lessons that share a slot.
    subject_id: int | str | None = None
    teacher_id: int | str | None = None
    cancelled: bool = False  # hidden unless the feed's filter asks for it


@dataclass
class Lookups:
    """Names behind the ids in the events feed."""

    # Keys are ids from the API; an item with no id looks up None, so None is a valid key here.
    subjects: dict[int | None, str] = field(default_factory=dict)
    users: dict[int | None, str] = field(default_factory=dict)
    hw_categories: dict[int | None, str] = field(default_factory=dict)


@dataclass
class FeedCache:
    """The last feed built (`ics`); `ts` is the clock reading its oldest data was fetched at."""

    ics: bytes | None = None
    ts: float = 0.0


JsonObject = dict[str, Any]
