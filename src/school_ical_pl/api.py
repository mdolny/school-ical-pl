"""Librus API side: authenticated GETs and the lookup tables (subjects, users, categories)."""

import logging
from collections.abc import Callable

import requests

from school_ical_pl.config import API_BASE, UA
from school_ical_pl.models import JsonObject, Lookups
from school_ical_pl.parse import parse_hw_categories, parse_subjects, parse_users
from school_ical_pl.portal import Runtime, get_api_token

log = logging.getLogger(__name__)


def api_get(api_token: str | None, endpoint: str) -> JsonObject:
    resp = requests.get(
        f"{API_BASE}/{endpoint}",
        headers={"User-Agent": UA, "Authorization": f"Bearer {api_token}"},
        timeout=30,
    )
    resp.raise_for_status()
    data: JsonObject = resp.json()
    return data


LOOKUP_TTL = 4 * 3600  # refresh lookups every 4 hours


def _load_table(
    api_token: str | None,
    login: str,
    endpoint: str,
    label: str,
    parse: Callable[[JsonObject], dict[int | None, str]],
) -> dict[int | None, str] | None:
    """One lookup table, or None (logged) when it cannot be loaded; the old table then stays."""
    try:
        table = parse(api_get(api_token, endpoint))
        log.info(f"Loaded {len(table)} {label} for {login}")
        return table
    except Exception as e:
        log.warning(f"Failed to load {endpoint} for {login}: {e}", exc_info=True)
        return None


def get_lookups(rt: Runtime, login: str) -> Lookups:
    api_token = get_api_token(rt, login)
    if login not in rt.state.lookups:
        rt.state.lookups[login] = Lookups()
    lk = rt.state.lookups[login]
    if rt.clock() - lk.ts > LOOKUP_TTL:
        subjects = _load_table(api_token, login, "Subjects", "subjects", parse_subjects)
        if subjects is not None:
            lk.subjects = subjects

        users = _load_table(api_token, login, "Users", "users", parse_users)
        if users is not None:
            lk.users = users

        categories = _load_table(
            api_token,
            login,
            "HomeWorks/Categories",
            "homework categories",
            parse_hw_categories,
        )
        if categories is not None:
            lk.hw_categories = categories

        lk.ts = rt.clock()
    return lk
