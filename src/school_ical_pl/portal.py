"""Librus portal side: OAuth login, token refresh, the child accounts and per-child API tokens.

Runtime state lives in a `Runtime` that `create_app` builds, not in module globals.
"""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import requests
from bs4 import BeautifulSoup, Tag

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
from school_ical_pl.errors import (
    AuthFailed,
    CircuitOpen,
    PortalChanged,
    RateLimited,
    TokenExpired,
    UpstreamUnavailable,
    check_status,
    json_object,
    send,
)
from school_ical_pl.models import Child, FeedCache, JsonObject, Lookups

log = logging.getLogger(__name__)


# Circuit breaker for password logins (architecture 3.2): after a login that is refused, or after a
# portal that no longer looks right, the next attempts wait 15 min, then 1 h, then 6 h (the last
# step repeats). A transient failure (timeout, 5xx, 429) only pauses logins: for a minute, or for a
# longer Retry-After (capped). A success resets everything.
BREAKER_STEPS = (15 * 60, 60 * 60, 6 * 3600)
TRANSIENT_PAUSE = 60
API_TOKEN_MAX_AGE = 5 * 3600  # refresh the child's API token every 5 h


@dataclass
class State:
    """Mutable runtime state. Secrets are kept out of `repr` so they cannot reach a log by accident."""

    portal_token: str | None = field(default=None, repr=False)
    portal_refresh: str | None = field(default=None, repr=False)
    children: dict[str, Child] = field(default_factory=dict)
    # The caches and lookups hold feed text and names of people, so they stay out of `repr` too.
    caches: dict[str, FeedCache] = field(default_factory=dict, repr=False)
    event_caches: dict[str, FeedCache] = field(default_factory=dict, repr=False)
    lookups: dict[str, Lookups] = field(default_factory=dict, repr=False)
    # Password-login breaker: consecutive refused logins, and the clock reading before which no
    # new login is tried (None while the breaker is closed).
    login_failures: int = 0
    login_blocked_until: float | None = None
    # (login, endpoint) pairs that answered 403/404, so the reason is logged once.
    unavailable_logged: set[tuple[str, str]] = field(default_factory=set)


@dataclass
class Runtime:
    """Everything a request needs: the settings, the mutable state and a monotonic clock."""

    settings: Settings
    clock: Callable[[], float] = time.monotonic
    state: State = field(default_factory=State, repr=False)


def _raise_if_busy(resp: requests.Response, what: str) -> None:
    """429 and 5xx say nothing about the password or the portal's shape: raise them as transient."""
    if resp.status_code == 429 or resp.status_code >= 500:
        check_status(resp, what)


def _login_form(session: requests.Session) -> tuple[str, dict[str, str]]:
    """Step 1: load the OAuth authorization page; return the CSRF token and the hidden form fields."""
    resp = send(
        "portal login page",
        lambda: session.get(PORTAL_AUTHORIZE, allow_redirects=True, timeout=30),
    )
    _raise_if_busy(resp, "portal login page")
    soup = BeautifulSoup(resp.text, "html.parser")
    csrf_meta = soup.find("meta", {"name": "csrf-token"})
    csrf = str(csrf_meta.get("content", "")) if isinstance(csrf_meta, Tag) else ""
    if not csrf:
        raise PortalChanged("portal login page: the CSRF token is missing")
    hidden = {
        str(inp["name"]): str(inp.get("value", ""))
        for inp in soup.find_all("input", {"type": "hidden"})
        if inp.get("name")
    }
    return csrf, hidden


def _post_credentials(
    rt: Runtime, session: requests.Session, csrf: str, hidden: dict[str, str]
) -> requests.Response:
    """Step 2: POST credentials; auto-follow is off so the app:// redirect can be caught."""
    login_hdrs = {"Referer": PORTAL_AUTHORIZE, "X-CSRF-TOKEN": csrf}
    resp = send(
        "portal login",
        lambda: session.post(
            PORTAL_LOGIN,
            data={
                "email": rt.settings.librus_email,
                "password": rt.settings.librus_pass,
                **hidden,
            },
            headers=login_hdrs,
            allow_redirects=False,
            timeout=30,
        ),
    )
    _raise_if_busy(resp, "portal login")
    return resp


def _hop(session: requests.Session, url: str) -> requests.Response:
    resp = send(
        "portal redirect",
        lambda: session.get(url, allow_redirects=False, timeout=30),
    )
    _raise_if_busy(resp, "portal redirect")
    return resp


def _follow_to_auth_code(session: requests.Session, resp: requests.Response) -> str:
    """Step 3: follow HTTP/HTTPS redirects by hand until app://librus?code=... shows up.

    Errors name the step only: a redirect `Location` can hold the one-time code or tokens.
    """
    if not resp.headers.get("Location"):
        # Librus answers bad credentials with the login form again, not with a redirect.
        raise AuthFailed("portal login was not accepted (no redirect)")
    for _ in range(10):
        loc = resp.headers.get("Location", "")
        if not loc:
            break
        m = re.search(r"app://librus\?code=([^&\s]+)", loc)
        if m:
            return m.group(1)
        if not loc.startswith("http"):
            break
        resp = _hop(session, loc)
    raise PortalChanged("OAuth code not found in the redirect chain")


def _exchange_code(session: requests.Session, auth_code: str) -> JsonObject:
    """Step 4: exchange the code for access and refresh tokens."""
    token_resp = send(
        "portal token exchange",
        lambda: session.post(
            PORTAL_TOKEN_URL,
            data={
                "client_id": CLIENT_ID,
                "grant_type": "authorization_code",
                "code": auth_code,
                "redirect_uri": REDIRECT_URI,
            },
            timeout=30,
        ),
    )
    if 400 <= token_resp.status_code < 500 and token_resp.status_code != 429:
        raise AuthFailed(f"portal token exchange: HTTP {token_resp.status_code}")
    check_status(token_resp, "portal token exchange")
    return json_object(token_resp, "portal token exchange")


def _store_tokens(rt: Runtime, tokens: JsonObject, what: str) -> None:
    try:
        access, refresh = tokens["access_token"], tokens["refresh_token"]
    except KeyError:
        raise PortalChanged(f"{what}: token keys are missing") from None
    rt.state.portal_token = access
    rt.state.portal_refresh = refresh


def _run_login(rt: Runtime) -> None:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": UA,
            "X-Requested-With": "pl.librus.librustv2",
        }
    )

    csrf, hidden = _login_form(session)
    resp = _post_credentials(rt, session, csrf, hidden)
    auth_code = _follow_to_auth_code(session, resp)
    _store_tokens(rt, _exchange_code(session, auth_code), "portal token exchange")
    log.info("Portal authentication successful")


def portal_auth(rt: Runtime) -> None:
    """Log in with the password, unless the breaker says to wait. Every login goes through here."""
    state = rt.state
    now = rt.clock()
    if state.login_blocked_until is not None and now < state.login_blocked_until:
        wait = int(state.login_blocked_until - now)
        raise CircuitOpen(f"password login suspended for another {wait} s")
    try:
        _run_login(rt)
    except (AuthFailed, PortalChanged):
        state.login_failures += 1
        step = BREAKER_STEPS[min(state.login_failures, len(BREAKER_STEPS)) - 1]
        state.login_blocked_until = now + step
        log.error(f"Password login failed; no new attempt for {step} s")
        raise
    except UpstreamUnavailable as e:
        hint = e.capped_retry_after if isinstance(e, RateLimited) else None
        # Never shorter than the default pause: each early attempt sends the password again.
        state.login_blocked_until = now + max(TRANSIENT_PAUSE, hint or 0)
        raise
    state.login_failures = 0
    state.login_blocked_until = None


def portal_refresh(rt: Runtime) -> None:
    resp = send(
        "portal token refresh",
        lambda: requests.post(
            PORTAL_TOKEN_URL,
            data={
                "client_id": CLIENT_ID,
                "grant_type": "refresh_token",
                "refresh_token": rt.state.portal_refresh,
            },
            headers={"User-Agent": UA},
            timeout=30,
        ),
    )
    if 400 <= resp.status_code < 500 and resp.status_code != 429:
        raise TokenExpired(f"portal token refresh: HTTP {resp.status_code}")
    check_status(resp, "portal token refresh")
    _store_tokens(rt, json_object(resp, "portal token refresh"), "portal token refresh")
    log.info("Portal token refreshed")


def portal_get(rt: Runtime, path: str) -> JsonObject:
    """GET on the portal API; a 401 refreshes the portal token once and retries once."""
    what = "portal API"

    def _get() -> requests.Response:
        return send(
            what,
            lambda: requests.get(
                PORTAL_API + path,
                headers={
                    "User-Agent": UA,
                    "Authorization": f"Bearer {rt.state.portal_token}",
                },
                timeout=30,
            ),
        )

    resp = _get()
    if resp.status_code == 401:
        portal_refresh(rt)
        resp = _get()
    check_status(resp, what)
    return json_object(resp, what)


def load_children(rt: Runtime) -> None:
    data = portal_get(rt, "/v3/SynergiaAccounts")
    children: dict[str, Child] = {}
    try:
        for acct in data.get("accounts", []):
            children[acct["login"]] = Child(name=acct["studentName"])
    except (KeyError, TypeError):
        raise PortalChanged("account list: expected keys are missing") from None
    rt.state.children = children
    names = [c.name for c in children.values()]
    log.info(f"Found {len(names)} child account(s): {names}")


def renew_api_token(rt: Runtime, login: str) -> str:
    """Get a new API token for a child (the token ladder) and reset its age.

    1. ask the portal for a fresh one (`portal_get` first refreshes an expired portal token with
       the portal refresh token); 2. only if the portal rejects that too, log in with the password,
       and only if the breaker is closed. Transient failures (5xx, timeouts) never lead to a login.
    """
    child = rt.state.children[login]
    path = f"/v3/SynergiaAccounts/fresh/{login}"
    try:
        data = portal_get(rt, path)
    except TokenExpired:
        portal_auth(rt)
        data = portal_get(rt, path)
    try:
        token: str = data["accessToken"]
    except KeyError:
        raise PortalChanged("API token: accessToken is missing") from None
    child.api_token = token
    child.api_token_ts = rt.clock()
    log.info(f"API token refreshed for {child.name}")
    return token


def get_api_token(rt: Runtime, login: str) -> str:
    child = rt.state.children[login]
    token, ts = child.api_token, child.api_token_ts
    if token is None or ts is None or rt.clock() - ts > API_TOKEN_MAX_AGE:
        return renew_api_token(rt, login)
    return token


def ensure_ready(rt: Runtime) -> None:
    if not rt.state.portal_token:
        portal_auth(rt)
    if not rt.state.children:
        try:
            load_children(rt)
        except TokenExpired:  # the portal token and its refresh token are both dead
            portal_auth(rt)
            load_children(rt)
