"""HTTP routes and the access-token check."""

import hmac
import logging
from collections.abc import Callable

from flask import Blueprint, Response, abort, current_app, jsonify, request
from flask.typing import ResponseReturnValue

from school_ical_pl.cache import Reading
from school_ical_pl.errors import RateLimited
from school_ical_pl.feeds import get_events_ics, get_ics
from school_ical_pl.models import FeedCache
from school_ical_pl.portal import Runtime, ensure_ready

log = logging.getLogger(__name__)

bp = Blueprint("school_ical_pl", __name__)


def _runtime() -> Runtime:
    rt: Runtime = current_app.extensions["school_ical_pl"]
    return rt


def _multithreaded() -> bool:
    """Whether the server can refresh in the background; one sync worker refreshes inline."""
    return bool(request.environ.get("wsgi.multithread"))


def _last_good(
    rt: Runtime, caches: dict[str, FeedCache], login: str
) -> tuple[bytes, float] | None:
    """The last built feed and its age, or None when there is none."""
    cache = caches.get(login)
    if cache is None or cache.ics is None:
        return None
    return cache.ics, rt.clock() - cache.ts


@bp.before_app_request
def _check_token() -> None:
    rt = _runtime()
    if not rt.settings.access_token:
        return  # token not configured, allow all (REQUIRE_AUTH=false only)
    if request.path == "/health":
        return  # health endpoint stays open for monitoring
    token = request.args.get("token", "")
    if not token or not hmac.compare_digest(token, rt.settings.access_token):
        abort(401)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@bp.route("/")
def index() -> ResponseReturnValue:
    rt = _runtime()
    try:
        ensure_ready(rt, background=_multithreaded())
    except Exception:
        log.exception("Startup failed")
        return jsonify({"error": "Service temporarily unavailable"}), 503
    qs = f"?token={rt.settings.access_token}" if rt.settings.access_token else ""
    return jsonify(
        {
            "calendars": {
                login: {
                    "name": c.name,
                    "timetable_url": f"/{login}/calendar.ics{qs}",
                    "events_url": f"/{login}/events.ics{qs}",
                }
                for login, c in rt.state.children.items()
            }
        }
    )


# What an unavailable feed tells clients: ask again in five minutes, unless Librus said otherwise.
RETRY_AFTER_SECONDS = 300
STALE_WARNING = '110 - "Response is stale"'
_ICS_TYPE = "text/calendar; charset=utf-8"  # passed as content_type: Flask adds none


def _unavailable(error: Exception) -> Response:
    hint = error.capped_retry_after if isinstance(error, RateLimited) else None
    return Response(
        "Service temporarily unavailable",
        status=503,
        headers={"Retry-After": str(hint or RETRY_AFTER_SECONDS)},
    )


def _serve_feed(
    login: str,
    get_feed: Callable[[Runtime, str, Reading], bytes],
    caches: Callable[[Runtime], dict[str, FeedCache]],
    filename: str,
    label: str,
) -> ResponseReturnValue:
    """Serve one child's feed: fresh, else from stale data with a Warning, else 503. Never an
    empty one.

    Recovery from an expired token (API token, then portal token, then password) happens inside
    the API layer. When a feed cannot be built, the last good one is served if it is not older
    than `max_stale`.
    """
    rt = _runtime()
    background = _multithreaded()
    # Made first, so that its time budget covers the login and the child list as well.
    reading = Reading(rt.cache, background=background)
    try:
        ensure_ready(rt, background=background)
    except Exception as e:
        log.exception("Auth error")
        return _unavailable(e)

    if login not in rt.state.children:
        return Response("Not found", status=404)

    try:
        ics = get_feed(rt, login, reading)
    except Exception as e:
        log.exception(f"{label} build failed for {login}")
        last = _last_good(rt, caches(rt), login)
        if last is None or last[1] > rt.cache.max_stale:
            return _unavailable(e)
        log.warning(f"Serving stale {label.lower()} cache for {login}")
        return _stale(last[0])

    if reading.stale:
        return _stale(ics)
    return Response(
        ics,
        content_type=_ICS_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _stale(ics: bytes) -> Response:
    return Response(ics, content_type=_ICS_TYPE, headers={"Warning": STALE_WARNING})


@bp.route("/<login>/calendar.ics")
def serve_ics(login: str) -> ResponseReturnValue:
    return _serve_feed(
        login, get_ics, lambda rt: rt.state.caches, f"{login}.ics", "Calendar"
    )


@bp.route("/<login>/events.ics")
def serve_events_ics(login: str) -> ResponseReturnValue:
    return _serve_feed(
        login,
        get_events_ics,
        lambda rt: rt.state.event_caches,
        f"{login}-events.ics",
        "Events calendar",
    )


def _child_health(rt: Runtime, login: str, name: str) -> dict[str, object]:
    health: dict[str, object] = {"name": name}
    for feed, caches in (
        ("timetable", rt.state.caches),
        ("events", rt.state.event_caches),
    ):
        last = _last_good(rt, caches, login)
        health[f"{feed}_cached"] = last is not None
        health[f"{feed}_age_seconds"] = None if last is None else int(last[1])
    return health


def _diagnostics(rt: Runtime) -> dict[str, object]:
    """What a token holder sees: login and breaker state and feed ages. No tokens or data."""
    state = rt.state
    blocked = state.login_blocked_until
    retry_in = max(0, int(blocked - rt.clock())) if blocked is not None else 0
    return {
        "status": "ok",
        "upstream_auth": state.portal_token is not None,
        "auth": "failed" if state.login_failures else "ok",
        "breaker": {
            "open": retry_in > 0,
            "failures": state.login_failures,
            "retry_in_seconds": retry_in,
        },
        "children": {
            login: _child_health(rt, login, child.name)
            for login, child in state.children.items()
        },
    }


@bp.route("/health")
def health() -> ResponseReturnValue:
    rt = _runtime()
    # Public health check — minimal info only.
    # Detailed diagnostics require a valid token.
    token = request.args.get("token", "")
    authenticated = rt.settings.access_token and hmac.compare_digest(
        token, rt.settings.access_token
    )

    if authenticated:
        return jsonify(_diagnostics(rt))

    return jsonify({"status": "ok"})
