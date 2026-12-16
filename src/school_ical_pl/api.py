"""Librus API side: authenticated GETs and the lookup tables (subjects, users, categories)."""

import logging
from collections.abc import Callable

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
from school_ical_pl.parse import parse_hw_categories, parse_subjects, parse_users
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


def _lookup(
    rt: Runtime,
    login: str,
    reading: Reading,
    endpoint: str,
    label: str,
    parse: Callable[[JsonObject], dict[int | None, str]],
) -> dict[int | None, str]:
    """One lookup table, cached. A table that cannot be loaded is empty and is not cached, so the
    next request tries again; one the school does not offer (403/404) is cached as empty.
    """

    def load() -> dict[int | None, str]:
        try:
            table = parse(api_get(rt, login, endpoint))
        except FeatureUnavailable as e:
            ref = child_ref(rt.settings, login)
            log.warning(f"{endpoint} is not available for {ref}: {e}")
            return {}
        log.info(f"Loaded {len(table)} {label} for {child_ref(rt.settings, login)}")
        return table

    try:
        return reading.get((login, endpoint), LOOKUPS_TTL, load, tolerated=True)
    except Exception as e:
        ref = child_ref(rt.settings, login)
        log.warning(f"Failed to load {endpoint} for {ref}: {e}", exc_info=True)
        return {}


def get_lookups(
    rt: Runtime, login: str, reading: Reading, *, categories: bool = True
) -> Lookups:
    """The name tables; `categories=False` leaves out the one only HomeWorks entries need."""
    return Lookups(
        subjects=_lookup(rt, login, reading, "Subjects", "subjects", parse_subjects),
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
