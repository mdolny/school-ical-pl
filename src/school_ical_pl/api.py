"""Librus API side: authenticated GETs and the lookup tables (subjects, users, categories)."""

import logging
from collections.abc import Callable, Iterable
from dataclasses import replace

import requests

from school_ical_pl import http
from school_ical_pl.cache import LOOKUPS_TTL, Reading
from school_ical_pl.config import API_BASE, UA
from school_ical_pl.errors import (
    FeatureUnavailable,
    check_status,
    json_object,
    send,
)
from school_ical_pl.links import child_ref
from school_ical_pl.models import JsonObject, Lookups
from school_ical_pl.parse import (
    parse_hw_categories,
    parse_lesson_subjects,
    parse_subjects,
    parse_users,
)
from school_ical_pl.portal import Runtime, get_api_token, renew_api_token

log = logging.getLogger(__name__)


def _api_request(api_token: str, endpoint: str) -> requests.Response:
    return send(
        "API",
        lambda: http.get(
            f"{API_BASE}/{endpoint}",
            headers={"User-Agent": UA, "Authorization": f"Bearer {api_token}"},
        ),
    )


def api_get(rt: Runtime, login: str, endpoint: str) -> JsonObject:
    """GET on the child's API. A 401 renews the API token (no password login unless the portal
    rejects that too) and retries once; a second 401 raises `TokenExpired`.

    Errors name the endpoint only, never the URL.
    """
    what = f"API {endpoint.split('?')[0]}"
    token = get_api_token(rt, login)
    resp = _api_request(token, endpoint)
    if resp.status_code == 401:
        resp = _api_request(renew_api_token(rt, login, rejected=token), endpoint)
    check_status(resp, what)
    return json_object(resp, what)


type Table[V] = dict[int | None, V]
type Names = Table[str]


def _loader[V](
    rt: Runtime,
    login: str,
    endpoint: str,
    label: str,
    parse: Callable[[JsonObject], Table[V]],
) -> Callable[[], Table[V]]:
    """What fetches one lookup table; one the school does not offer (403/404) is empty."""

    def load() -> Table[V]:
        try:
            table = parse(api_get(rt, login, endpoint))
        except FeatureUnavailable as e:
            ref = child_ref(rt.settings, login)
            log.warning(f"{endpoint} is not available for {ref}: {e}")
            return {}
        log.info(f"Loaded {len(table)} {label} for {child_ref(rt.settings, login)}")
        return table

    return load


def _lookup[V](
    rt: Runtime,
    login: str,
    reading: Reading,
    endpoint: str,
    label: str,
    parse: Callable[[JsonObject], Table[V]],
) -> Table[V]:
    """One lookup table, cached. A table that cannot be loaded is empty and is not cached, so the
    next request tries again; one the school does not offer (403/404) is cached as empty.
    """
    load = _loader(rt, login, endpoint, label, parse)
    try:
        return reading.get((login, endpoint), LOOKUPS_TTL, load, tolerated=True)
    except Exception as e:
        ref = child_ref(rt.settings, login)
        log.warning(f"Failed to load {endpoint} for {ref}: {e}", exc_info=True)
        return {}


def _completed[V](
    rt: Runtime,
    login: str,
    reading: Reading,
    endpoint: str,
    label: str,
    parse: Callable[[JsonObject], Table[V]],
    table: Table[V],
    used: Iterable[int | None],
    *,
    alarm: bool = True,
) -> Table[V]:
    """`table`, fetched anew when it lacks an id that entries use: something was added since.

    An id that the new table lacks too is not asked for again, and is logged when `alarm` is set
    (the caller reports it otherwise). An empty table is a
    lookup that failed or is not offered, not a missing id, so it is left as it is.
    """
    tried = rt.state.lookups_tried
    wanted = {i for i in used if i is not None and i not in table}
    new = {i for i in wanted if (login, endpoint, i) not in tried}
    if not table or not new:
        return table
    ref = child_ref(rt.settings, login)
    try:
        load = _loader(rt, login, endpoint, label, parse)
        table = reading.reload((login, endpoint), load)
    except Exception as e:
        log.warning(f"Failed to reload {endpoint} for {ref}: {e}", exc_info=True)
        return table
    still = new - table.keys()
    if still:
        tried.update((login, endpoint, i) for i in still)
    if still and alarm:
        log.warning(
            f"PORTAL_CHANGED {endpoint}: {len(still)} id(s) that entries use are not "
            f"listed for {ref}"
        )
    return table


def complete_lookups(
    rt: Runtime,
    login: str,
    reading: Reading,
    lookups: Lookups,
    *,
    subject_ids: Iterable[int | None],
    category_ids: Iterable[int | None] = (),
) -> Lookups:
    """A copy of `lookups` with the tables that lack one of these ids fetched anew."""
    return replace(
        lookups,
        subjects=_completed(
            rt,
            login,
            reading,
            "Subjects",
            "subjects",
            parse_subjects,
            lookups.subjects,
            subject_ids,
        ),
        hw_categories=_completed(
            rt,
            login,
            reading,
            "HomeWorks/Categories",
            "homework categories",
            parse_hw_categories,
            lookups.hw_categories,
            category_ids,
        ),
    )


def subject_names(rt: Runtime, login: str, reading: Reading) -> Names:
    """Subject id -> name, cached; empty when it cannot be loaded."""
    return _lookup(rt, login, reading, "Subjects", "subjects", parse_subjects)


def get_lookups(
    rt: Runtime, login: str, reading: Reading, *, categories: bool = True
) -> Lookups:
    """The name tables; `categories=False` leaves out the one only HomeWorks entries need."""
    return Lookups(
        subjects=subject_names(rt, login, reading),
        users=_lookup(rt, login, reading, "Users", "users", parse_users),
        hw_categories=_lookup(
            rt,
            login,
            reading,
            "HomeWorks/Categories",
            "homework categories",
            parse_hw_categories,
        )
        if categories
        else {},
    )


def lesson_subjects(
    rt: Runtime, login: str, reading: Reading, lesson_ids: Iterable[int]
) -> Table[int]:
    """Lesson id -> subject id, cached like the name tables; empty when it cannot be loaded.

    A lesson that is not listed is no alarm: the caller counts what stays without a subject.
    """
    endpoint, label, parse = "Lessons", "lessons", parse_lesson_subjects
    table = _lookup(rt, login, reading, endpoint, label, parse)
    return _completed(
        rt, login, reading, endpoint, label, parse, table, lesson_ids, alarm=False
    )
