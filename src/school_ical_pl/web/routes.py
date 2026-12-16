"""HTTP routes and the access-token check."""

import hmac
import logging
from collections.abc import Callable

from flask import Blueprint, Response, abort, current_app, jsonify, request
from flask.typing import ResponseReturnValue

from school_ical_pl.errors import RateLimited
from school_ical_pl.feeds import get_cached_events_ics, get_cached_ics
from school_ical_pl.models import FeedCache
from school_ical_pl.portal import Runtime, ensure_ready

log = logging.getLogger(__name__)

bp = Blueprint("school_ical_pl", __name__)


def _runtime() -> Runtime:
    rt: Runtime = current_app.extensions["school_ical_pl"]
    return rt


def _cached_ics(caches: dict[str, FeedCache], login: str) -> bytes | None:
    """The cached feed for `login`, or None when nothing (or only a failed build) is cached."""
    cache = caches.get(login)
    return cache.ics if cache else None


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
        ensure_ready(rt)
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
_ICS_TYPE = "text/calendar; charset=utf-8"


def _unavailable(error: Exception) -> Response:
    hint = error.capped_retry_after if isinstance(error, RateLimited) else None
    return Response(
        "Service temporarily unavailable",
        status=503,
        headers={"Retry-After": str(hint or RETRY_AFTER_SECONDS)},
    )


def _serve_feed(
    login: str,
    get_ics: Callable[[Runtime, str], bytes],
    caches: Callable[[Runtime], dict[str, FeedCache]],
    filename: str,
    label: str,
) -> ResponseReturnValue:
    """Serve one child's feed: fresh, else the last good one (stale), else 503. Never an empty one.

    Recovery from an expired token (API token, then portal token, then password) happens inside
    the API layer; a build that still fails here leaves the cache untouched.
    """
    rt = _runtime()
    try:
        ensure_ready(rt)
    except Exception as e:
        log.exception("Auth error")
        return _unavailable(e)

    if login not in rt.state.children:
        return Response("Not found", status=404)

    try:
        ics = get_ics(rt, login)
    except Exception as e:
        log.exception(f"{label} build failed for {login}")
        stale = _cached_ics(caches(rt), login)
        if stale:
            log.warning(f"Serving stale {label.lower()} cache for {login}")
            return Response(
                stale, mimetype=_ICS_TYPE, headers={"Warning": STALE_WARNING}
            )
        return _unavailable(e)

    return Response(
        ics,
        mimetype=_ICS_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@bp.route("/<login>/calendar.ics")
def serve_ics(login: str) -> ResponseReturnValue:
    return _serve_feed(
        login, get_cached_ics, lambda rt: rt.state.caches, f"{login}.ics", "Calendar"
    )


@bp.route("/<login>/events.ics")
def serve_events_ics(login: str) -> ResponseReturnValue:
    return _serve_feed(
        login,
        get_cached_events_ics,
        lambda rt: rt.state.event_caches,
        f"{login}-events.ics",
        "Events calendar",
    )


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
        return jsonify(
            {
                "status": "ok",
                "upstream_auth": rt.state.portal_token is not None,
                "children": {
                    login: {
                        "name": c.name,
                        "timetable_cached": _cached_ics(rt.state.caches, login)
                        is not None,
                        "events_cached": _cached_ics(rt.state.event_caches, login)
                        is not None,
                    }
                    for login, c in rt.state.children.items()
                },
            }
        )

    return jsonify({"status": "ok"})
