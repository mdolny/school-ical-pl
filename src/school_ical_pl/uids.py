"""Event UIDs in the two schemes (UID_SCHEME).

- v1: the readable UIDs existing subscribers have, login included.
- v2: `sha1(account|child|kind|upstream_id)@UID_DOMAIN`, the default. The account is the lowercased
  LIBRUS_EMAIL and the child is the login; neither is readable in the UID. It is not keyed with
  ACCESS_TOKEN, so changing the token keeps every UID.

The API gives timetable lessons no id, so their upstream id is the date and the lesson number, plus
the discriminator (subject and teacher) when lessons share that slot.
"""

import hashlib
from collections import Counter
from collections.abc import Sequence

from school_ical_pl.config import V1, Settings
from school_ical_pl.models import Lesson

# What v1 calls each kind of event.
V1_PREFIXES = {"exam": "event", "meeting": "ptc", "freeday": "freeday"}


def _sha1(text: str) -> str:
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()


def _v2(settings: Settings, login: str, kind: str, upstream_id: str) -> str:
    digest = _sha1(f"{settings.account}|{login}|{kind}|{upstream_id}")
    return f"{digest}@{settings.uid_domain}"


def event_uid(settings: Settings, login: str, kind: str, item_id: int) -> str:
    """The UID of an exam, meeting or free day (`kind`)."""
    if settings.uid_scheme == V1:
        return f"librus-{V1_PREFIXES[kind]}-{login}-{item_id}@{settings.uid_domain}"
    return _v2(settings, login, kind, str(item_id))


def _part(item_id: object, name: str) -> str:
    """The id; without one, a short hash of the name, which keeps the name out of the UID."""
    if item_id is not None:
        return str(item_id)
    return _sha1(name)[:8]


def _discriminator(lesson: Lesson, separator: str) -> str:
    subject = _part(lesson.subject_id, lesson.subject)
    return f"{subject}{separator}{_part(lesson.teacher_id, lesson.teacher)}"


def _numbered(keys: Sequence[str], separator: str) -> list[str]:
    """The keys in order, with a running number on each repeat."""
    seen: Counter[str] = Counter()
    numbered: list[str] = []
    for key in keys:
        seen[key] += 1
        numbered.append(f"{key}{separator}{seen[key]}" if seen[key] > 1 else key)
    return numbered


def _lesson_keys(lessons: Sequence[Lesson], separator: str) -> list[str]:
    """Date and lesson number; lessons that share a slot, as group splits do, add the discriminator.

    So a substitute teacher keeps the UID of a lesson that is alone in its slot.
    """
    slots = Counter((lesson.date_key, lesson.number) for lesson in lessons)
    keys: list[str] = []
    for lesson in lessons:
        key = f"{lesson.date_key}{separator}{lesson.number}"
        if slots[lesson.date_key, lesson.number] > 1:
            key = f"{key}{separator}{_discriminator(lesson, separator)}"
        keys.append(key)
    return _numbered(keys, separator)


def lesson_uids(lessons: Sequence[Lesson], settings: Settings, login: str) -> list[str]:
    """One UID per lesson, in the same order."""
    if settings.uid_scheme == V1:
        keys = _lesson_keys(lessons, "-")
        return [f"librus-{login}-{key}@{settings.uid_domain}" for key in keys]
    return [_v2(settings, login, "lesson", key) for key in _lesson_keys(lessons, "|")]
