"""The link builder of the subscribe page (AC6.3): what its form sends, as a feed's filter query.

The query is checked by `parse_filter`, so the page offers no link that a feed would refuse.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from werkzeug.datastructures import MultiDict

from school_ical_pl.filters import (
    APPLIES,
    EXAM,
    FREEDAY,
    HIDE,
    MEETING,
    OTHER,
    QUIZ,
    SHOW,
    STRIKE,
    FilterError,
    normalise,
    parse_filter,
)

TYPE_ORDER = (EXAM, QUIZ, OTHER, MEETING, FREEDAY)
CANCELLED_ORDER = (HIDE, SHOW, STRIKE)
DEFAULT_TIME = "18:00"
# Below what gunicorn accepts in a request line (4094) and what a QR code holds.
MAX_LINK_LENGTH = 2000


@dataclass(frozen=True)
class Choices:
    """The form as it was sent, valid or not, so that the page can show it again."""

    types: tuple[str, ...]
    subjects: tuple[str, ...]
    cancelled: str
    remind: str  # days before; "" is off
    at: str
    lang: str


def read_choices(args: MultiDict[str, str], default_lang: str) -> Choices:
    return Choices(
        types=tuple(args.getlist("types")),
        subjects=tuple(args.getlist("subject")),
        cancelled=args.get("cancelled", HIDE),
        remind=args.get("remind", ""),
        at=args.get("at", DEFAULT_TIME),
        lang=args.get("calendar_lang", default_lang),
    )


def filter_query(choices: Choices, kind: str, default_lang: str) -> str:
    """What to add to a `kind` feed's link; defaults are left out. Raises `FilterError`."""
    given = {
        "types": ",".join(choices.types),
        "subjects": ",".join(choices.subjects),
        "cancelled": "" if choices.cancelled == HIDE else choices.cancelled,
        "reminder": f"{choices.remind}d@{choices.at}" if choices.remind else "",
        "lang": "" if choices.lang == default_lang else choices.lang,
    }
    pairs = [(k, v) for k, v in given.items() if v and k in APPLIES[kind]]
    parse_filter(MultiDict(pairs), kind, default_lang)
    return urlencode(pairs, safe=",:@", quote_via=quote)


def offered_subjects(names: Iterable[str]) -> list[str]:
    """The names a link can carry (no comma, for one), each once, in alphabetical order."""
    usable: dict[str, str] = {}
    for name in names:
        try:
            parsed = parse_filter(MultiDict([("subjects", name)]), "calendar")
        except FilterError:
            continue
        if parsed.subjects == frozenset({normalise(name)}):
            usable.setdefault(normalise(name), name.strip())
    return [usable[key] for key in sorted(usable)]
