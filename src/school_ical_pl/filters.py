"""Feed filters from the query string (AC4.1, AC4.2): what a feed leaves out and whether it reminds.

`types=exam,quiz,other,meeting,freeday` (events), `subjects=Name,Name` (every feed),
`cancelled=hide|show|strike` (timetable), `reminder=<days>d@<HH:MM>` (events, homework),
`lang=pl|en` (every feed). Other parameters are ignored. A `FeedFilter` is normalised and hashable,
so it is also the key of a feed's cached copy.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import time

from werkzeug.datastructures import MultiDict

from school_ical_pl.i18n import LANGUAGES, PL

HIDE, SHOW, STRIKE = "hide", "show", "strike"  # cancelled=
CANCELLED_MODES = (HIDE, SHOW, STRIKE)
EXAM, QUIZ, OTHER, MEETING, FREEDAY = "exam", "quiz", "other", "meeting", "freeday"
TYPES = frozenset({EXAM, QUIZ, OTHER, MEETING, FREEDAY})
ENTRY_TYPES = frozenset({EXAM, QUIZ, OTHER})  # told apart by their Librus category name
APPLIES = {
    "calendar": ("subjects", "cancelled", "lang"),
    "events": ("types", "subjects", "reminder", "lang"),
    "homework": ("subjects", "reminder", "lang"),
}
_PARAMETERS = ("types", "subjects", "cancelled", "reminder", "lang")
MAX_SUBJECTS = 20
MAX_SUBJECT_LENGTH = 64
_REMINDER = re.compile(r"([0-7])d@([01][0-9]|2[0-3]):([0-5][0-9])")
_CATEGORY_WORDS = {
    EXAM: ("sprawdzian", "praca klasowa", "klasówka"),
    QUIZ: ("kartkówka",),
}


class FilterError(ValueError):
    """An invalid filter. The message is the parameter's name, never what was sent."""


@dataclass(frozen=True)
class Reminder:
    days_before: int
    at: time


@dataclass(frozen=True)
class FeedFilter:
    types: frozenset[str] | None = None  # None: all of them
    subjects: frozenset[str] | None = None  # normalised names; None: all of them
    cancelled: str = HIDE
    reminder: Reminder | None = None
    lang: str | None = None  # None: the default language (FEED_LANG)

    def wants_type(self, kind: str) -> bool:
        return self.types is None or kind in self.types

    def wants_subject(self, name: str) -> bool:
        return self.subjects is None or normalise(name) in self.subjects

    @property
    def needs_categories(self) -> bool:
        """Whether telling exams, quizzes and the rest apart changes what is in the feed."""
        chosen = ENTRY_TYPES & (self.types or frozenset())
        return bool(chosen) and chosen != ENTRY_TYPES


def normalise(name: str) -> str:
    """A subject name as it is compared: composed, without outer spaces, case-folded."""
    return unicodedata.normalize("NFC", name).strip().casefold()


def entry_type(category: str) -> str:
    """exam, quiz or other, from the name of a Librus homework category."""
    name = normalise(category)
    for kind, words in _CATEGORY_WORDS.items():
        if any(word in name for word in words):
            return kind
    return OTHER


def _types(value: str) -> frozenset[str]:
    types = frozenset(value.split(","))
    if not types <= TYPES:
        raise FilterError("types")
    return types


def _subjects(value: str) -> frozenset[str]:
    names = [normalise(name) for name in value.split(",")]
    # U+FFFD is what the query parser leaves in place of bytes that are not UTF-8.
    valid = all(
        name
        and len(name) <= MAX_SUBJECT_LENGTH
        and name.isprintable()
        and "\ufffd" not in name
        for name in names
    )
    if not valid or len(set(names)) > MAX_SUBJECTS:
        raise FilterError("subjects")
    return frozenset(names)


def _cancelled(value: str) -> str:
    if value not in CANCELLED_MODES:
        raise FilterError("cancelled")
    return value


def _reminder(value: str) -> Reminder:
    match = _REMINDER.fullmatch(value)
    if match is None:
        raise FilterError("reminder")
    days, hour, minute = (int(part) for part in match.groups())
    return Reminder(days, time(hour, minute))


def _lang(value: str, default: str) -> str | None:
    """None for the default, so that asking for it by name is not a separate copy of the feed."""
    if value not in LANGUAGES:
        raise FilterError("lang")
    return None if value == default else value


def parse_filter(
    args: MultiDict[str, str], kind: str, default_lang: str = PL
) -> FeedFilter:
    """The filter of a `kind` feed ("calendar", "events" or "homework"). Raises `FilterError`."""
    given: dict[str, str] = {}
    for name in _PARAMETERS:
        values = args.getlist(name)
        if not values:
            continue
        if len(values) > 1 or name not in APPLIES[kind]:
            raise FilterError(name)
        given[name] = values[0]
    return FeedFilter(
        types=_types(given["types"]) if "types" in given else None,
        subjects=_subjects(given["subjects"]) if "subjects" in given else None,
        cancelled=_cancelled(given.get("cancelled", HIDE)),
        reminder=_reminder(given["reminder"]) if "reminder" in given else None,
        lang=_lang(given["lang"], default_lang) if "lang" in given else None,
    )
