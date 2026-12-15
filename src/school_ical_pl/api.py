"""Librus API side: authenticated GETs and the lookup tables (subjects, users, categories)."""

import logging

import requests

from school_ical_pl.config import API_BASE, UA
from school_ical_pl.portal import Runtime, get_api_token

log = logging.getLogger(__name__)


def api_get(api_token, endpoint):
    resp = requests.get(
        f"{API_BASE}/{endpoint}",
        headers={"User-Agent": UA, "Authorization": f"Bearer {api_token}"},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


LOOKUP_TTL = 4 * 3600  # refresh lookups every 4 hours


def get_lookups(rt: Runtime, login):
    api_token = get_api_token(rt, login)
    if login not in rt.state["lookups"]:
        rt.state["lookups"][login] = {
            "subjects": {},
            "users": {},
            "hw_categories": {},
            "ts": 0.0,
        }
    lk = rt.state["lookups"][login]
    if rt.clock() - lk["ts"] > LOOKUP_TTL:
        try:
            subjects_data = api_get(api_token, "Subjects")
            lk["subjects"] = {
                s["Id"]: s.get("Name", "?") for s in subjects_data.get("Subjects", [])
            }
            log.info(f"Loaded {len(lk['subjects'])} subjects for {login}")
        except Exception as e:
            log.warning(f"Failed to load Subjects for {login}: {e}", exc_info=True)

        try:
            users_data = api_get(api_token, "Users")
            lk["users"] = {
                u["Id"]: f"{u.get('FirstName', '')} {u.get('LastName', '')}".strip()
                for u in users_data.get("Users", [])
            }
            log.info(f"Loaded {len(lk['users'])} users for {login}")
        except Exception as e:
            log.warning(f"Failed to load Users for {login}: {e}", exc_info=True)

        try:
            cat_data = api_get(api_token, "HomeWorks/Categories")
            lk["hw_categories"] = {
                c["Id"]: c.get("Name", "?") for c in cat_data.get("Categories", [])
            }
            log.info(
                f"Loaded {len(lk['hw_categories'])} homework categories for {login}"
            )
        except Exception as e:
            log.warning(
                f"Failed to load HomeWorks/Categories for {login}: {e}", exc_info=True
            )

        lk["ts"] = rt.clock()
    return lk
