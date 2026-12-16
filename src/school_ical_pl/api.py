"""Librus API side: authenticated GETs and the lookup tables (subjects, users, categories)."""

import logging
from collections.abc import Callable

import requests

from school_ical_pl.config import API_BASE, UA
from school_ical_pl.errors import check_status, json_object, send
from school_ical_pl.models import JsonObject, Lookups
from school_ical_pl.parse import parse_hw_categories, parse_subjects, parse_users
from school_ical_pl.portal import Runtime, get_api_token, renew_api_token

log = logging.getLogger(__name__)


def _api_request(api_token: str, endpoint: str) -> requests.Response:
    return send(
        "API",
        lambda: requests.get(
            f"{API_BASE}/{endpoint}",
            headers={"User-Agent": UA, "Authorization": f"Bearer {api_token}"},
            timeout=30,
        ),
    )


def api_get(rt: Runtime, login: str, endpoint: str) -> JsonObject:
    """GET on the child's API. A 401 renews the API token (no password login unless the portal
    rejects that too) and retries once; a second 401 raises `TokenExpired`.

    Errors name the endpoint only, never the URL.
    """
    what = f"API {endpoint.split('?')[0]}"
    resp = _api_request(get_api_token(rt, login), endpoint)
    if resp.status_code == 401:
        resp = _api_request(renew_api_token(rt, login), endpoint)
    check_status(resp, what)
    return json_object(resp, what)


LOOKUP_TTL = 4 * 3600  # refresh lookups every 4 hours


def _load_table(
    rt: Runtime,
    login: str,
    endpoint: str,
    label: str,
    parse: Callable[[JsonObject], dict[int | None, str]],
) -> dict[int | None, str] | None:
    """One lookup table, or None (logged) when it cannot be loaded; the old table then stays."""
    try:
        table = parse(api_get(rt, login, endpoint))
        log.info(f"Loaded {len(table)} {label} for {login}")
        return table
    except Exception as e:
        log.warning(f"Failed to load {endpoint} for {login}: {e}", exc_info=True)
        return None


def get_lookups(rt: Runtime, login: str) -> Lookups:
    get_api_token(rt, login)
    if login not in rt.state.lookups:
        rt.state.lookups[login] = Lookups()
    lk = rt.state.lookups[login]
    if lk.ts is None or rt.clock() - lk.ts > LOOKUP_TTL:
        subjects = _load_table(rt, login, "Subjects", "subjects", parse_subjects)
        if subjects is not None:
            lk.subjects = subjects

        users = _load_table(rt, login, "Users", "users", parse_users)
        if users is not None:
            lk.users = users

        categories = _load_table(
            rt,
            login,
            "HomeWorks/Categories",
            "homework categories",
            parse_hw_categories,
        )
        if categories is not None:
            lk.hw_categories = categories

        lk.ts = rt.clock()
    return lk
