"""Librus portal side: OAuth login, token refresh, the child accounts and per-child API tokens.

Runtime state lives in a `Runtime` that `create_app` builds, not in module globals.
"""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import requests
from bs4 import BeautifulSoup

from school_ical_pl.config import (
    CLIENT_ID,
    PORTAL_API,
    PORTAL_AUTHORIZE,
    PORTAL_LOGIN,
    PORTAL_TOKEN_URL,
    REDIRECT_URI,
    UA,
    Settings,
)

log = logging.getLogger(__name__)


@dataclass
class Child:
    """One child account. The API token is a secret, so it stays out of `repr`."""

    name: str
    api_token: str | None = field(default=None, repr=False)
    api_token_ts: float = 0.0


@dataclass
class State:
    """Mutable runtime state. Secrets are kept out of `repr` so they cannot reach a log by accident."""

    portal_token: str | None = field(default=None, repr=False)
    portal_refresh: str | None = field(default=None, repr=False)
    children: dict[str, Child] = field(default_factory=dict)
    # The caches and lookups hold feed text and names of people, so they stay out of `repr` too.
    caches: dict[str, dict[str, Any]] = field(
        default_factory=dict, repr=False
    )  # {ics, ts}
    event_caches: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)
    lookups: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)


@dataclass
class Runtime:
    """Everything a request needs: the settings, the mutable state and a monotonic clock."""

    settings: Settings
    clock: Callable[[], float] = time.monotonic
    state: State = field(default_factory=State, repr=False)


def portal_auth(rt: Runtime):
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": UA,
            "X-Requested-With": "pl.librus.librustv2",
        }
    )

    # 1. Load the OAuth authorization page → get CSRF + hidden form fields
    resp = session.get(PORTAL_AUTHORIZE, allow_redirects=True, timeout=30)
    soup = BeautifulSoup(resp.text, "html.parser")
    csrf_meta = soup.find("meta", {"name": "csrf-token"})
    csrf = csrf_meta["content"] if csrf_meta else None
    hidden = {
        inp["name"]: inp.get("value", "")
        for inp in soup.find_all("input", {"type": "hidden"})
        if inp.get("name")
    }

    # 2. POST credentials — disable auto-follow so we can catch the app:// redirect
    login_hdrs = {"Referer": PORTAL_AUTHORIZE}
    if csrf:
        login_hdrs["X-CSRF-TOKEN"] = csrf
    resp = session.post(
        PORTAL_LOGIN,
        data={
            "email": rt.settings.librus_email,
            "password": rt.settings.librus_pass,
            **hidden,
        },
        headers=login_hdrs,
        allow_redirects=False,
        timeout=30,
    )

    # 3. Manually follow HTTP/HTTPS redirects until we hit app://librus?code=...
    auth_code = None
    for _ in range(10):
        loc = resp.headers.get("Location", "")
        if not loc:
            break
        m = re.search(r"app://librus\?code=([^&\s]+)", loc)
        if m:
            auth_code = m.group(1)
            break
        if loc.startswith("http"):
            resp = session.get(loc, allow_redirects=False, timeout=30)
        else:
            break
    if not auth_code:
        raise RuntimeError(
            f"OAuth code not found in redirect chain. Last location: {resp.headers.get('Location', 'none')}"
        )

    # 4. Exchange code for access + refresh tokens
    token_resp = session.post(
        PORTAL_TOKEN_URL,
        data={
            "client_id": CLIENT_ID,
            "grant_type": "authorization_code",
            "code": auth_code,
            "redirect_uri": REDIRECT_URI,
        },
        timeout=30,
    )
    token_resp.raise_for_status()
    t = token_resp.json()
    rt.state.portal_token = t["access_token"]
    rt.state.portal_refresh = t["refresh_token"]
    log.info("Portal authentication successful")


def portal_refresh(rt: Runtime):
    resp = requests.post(
        PORTAL_TOKEN_URL,
        data={
            "client_id": CLIENT_ID,
            "grant_type": "refresh_token",
            "refresh_token": rt.state.portal_refresh,
        },
        headers={"User-Agent": UA},
        timeout=30,
    )
    resp.raise_for_status()
    t = resp.json()
    rt.state.portal_token = t["access_token"]
    rt.state.portal_refresh = t["refresh_token"]
    log.info("Portal token refreshed")


def portal_get(rt: Runtime, path):
    def _get():
        return requests.get(
            PORTAL_API + path,
            headers={
                "User-Agent": UA,
                "Authorization": f"Bearer {rt.state.portal_token}",
            },
            timeout=30,
        )

    resp = _get()
    if resp.status_code == 401:
        portal_refresh(rt)
        resp = _get()
    resp.raise_for_status()
    return resp.json()


def load_children(rt: Runtime):
    data = portal_get(rt, "/v3/SynergiaAccounts")
    rt.state.children = {}
    for acct in data.get("accounts", []):
        login = acct["login"]
        rt.state.children[login] = Child(name=acct["studentName"])
    names = [c.name for c in rt.state.children.values()]
    log.info(f"Found {len(names)} child account(s): {names}")


def get_api_token(rt: Runtime, login):
    child = rt.state.children[login]
    if rt.clock() - child.api_token_ts > 5 * 3600:  # refresh every 5h
        data = portal_get(rt, f"/v3/SynergiaAccounts/fresh/{login}")
        child.api_token = data["accessToken"]
        child.api_token_ts = rt.clock()
        log.info(f"API token refreshed for {child.name}")
    return child.api_token


def ensure_ready(rt: Runtime):
    if not rt.state.portal_token:
        portal_auth(rt)
    if not rt.state.children:
        load_children(rt)
