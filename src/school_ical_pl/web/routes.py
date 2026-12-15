"""HTTP routes and the access-token check."""

import hmac
import logging

from flask import Blueprint, Response, abort, current_app, jsonify, request
from flask.typing import ResponseReturnValue

from school_ical_pl.feeds import get_cached_events_ics, get_cached_ics
from school_ical_pl.models import FeedCache
from school_ical_pl.portal import Runtime, ensure_ready, portal_auth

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


@bp.route("/<login>/calendar.ics")
def serve_ics(login: str) -> ResponseReturnValue:
    rt = _runtime()
    try:
        ensure_ready(rt)
    except Exception:
        log.exception("Auth error")
        return Response("Service temporarily unavailable", status=503)

    if login not in rt.state.children:
        return Response("Not found", status=404)

    try:
        ics = get_cached_ics(rt, login)
    except Exception:
        log.exception(f"Calendar build failed for {login}")
        try:  # re-auth once and retry
            portal_auth(rt)
            rt.state.caches.pop(login, None)
            ics = get_cached_ics(rt, login)
        except Exception:
            log.exception(f"Calendar retry failed for {login}")
            stale = _cached_ics(rt.state.caches, login)
            if stale:
                log.warning(f"Serving stale cache for {login}")
                return Response(stale, mimetype="text/calendar; charset=utf-8")
            return Response("Service temporarily unavailable", status=503)

    return Response(
        ics,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{login}.ics"'},
    )


@bp.route("/<login>/events.ics")
def serve_events_ics(login: str) -> ResponseReturnValue:
    rt = _runtime()
    try:
        ensure_ready(rt)
    except Exception:
        log.exception("Auth error")
        return Response("Service temporarily unavailable", status=503)

    if login not in rt.state.children:
        return Response("Not found", status=404)

    try:
        ics = get_cached_events_ics(rt, login)
    except Exception:
        log.exception(f"Events calendar build failed for {login}")
        try:  # re-auth once and retry
            portal_auth(rt)
            rt.state.event_caches.pop(login, None)
            rt.state.lookups.pop(login, None)
            ics = get_cached_events_ics(rt, login)
        except Exception:
            log.exception(f"Events retry failed for {login}")
            stale = _cached_ics(rt.state.event_caches, login)
            if stale:
                log.warning(f"Serving stale events cache for {login}")
                return Response(stale, mimetype="text/calendar; charset=utf-8")
            return Response("Service temporarily unavailable", status=503)

    return Response(
        ics,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{login}-events.ics"'},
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
