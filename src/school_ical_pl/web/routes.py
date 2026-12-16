"""HTTP routes and the token check.

`/feeds/<feed_id>/<kind>.ics` is the canonical address of a feed; `/<login>/<kind>.ics` is the old
one, kept as an alias. A feed takes its link token (see `links`); `/` and the `/health` details take
ACCESS_TOKEN.
"""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode

from flask import Blueprint, Response, abort, current_app, jsonify, request
from flask.typing import ResponseReturnValue
from werkzeug.datastructures import MultiDict

from school_ical_pl.cache import Reading
from school_ical_pl.config import Settings
from school_ical_pl.errors import RateLimited
from school_ical_pl.feeds import get_events_ics, get_homework_ics, get_ics
from school_ical_pl.filters import FeedFilter, FilterError, parse_filter
from school_ical_pl.links import child_ref, feed_id, feed_token, token_matches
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


def _last_good(rt: Runtime, cache: FeedCache | None) -> tuple[bytes, float] | None:
    """The last built feed and its age, or None when there is none."""
    if cache is None or cache.ics is None:
        return None
    return cache.ics, rt.clock() - cache.ts


def _given_token() -> str:
    """The `token` parameter; "" when the query string is not even text (raw bytes, L1)."""
    try:
        return request.args.get("token", "")
    except UnicodeDecodeError:
        return ""


def _expected_token(settings: Settings) -> str:
    """The token this request needs: a feed's link token, else ACCESS_TOKEN.

    Computed from the URL alone, so nothing goes upstream for a request without it.
    """
    args = request.view_args or {}
    kind = args.get("kind")
    if kind is None:
        return settings.access_token
    fid = args.get("feed_id") or feed_id(settings, args["login"])
    return feed_token(settings, fid, kind)


@bp.before_app_request
def _check_token() -> None:
    settings = _runtime().settings
    if not settings.access_token:
        return  # token not configured, allow all (REQUIRE_AUTH=false only)
    if request.path == "/health":
        return  # health endpoint stays open for monitoring
    token = _given_token()
    if not token or not token_matches(token, _expected_token(settings)):
        abort(401)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def _feed_url(settings: Settings, fid: str, kind: str) -> str:
    token = feed_token(settings, fid, kind)
    query = f"?{urlencode({'token': token})}" if token else ""
    return f"/feeds/{fid}/{kind}.ics{query}"


def _index_entry(settings: Settings, login: str, name: str) -> dict[str, str]:
    fid = feed_id(settings, login)
    return {
        "name": name,
        "feed_id": fid,
        "timetable_url": _feed_url(settings, fid, "calendar"),
        "events_url": _feed_url(settings, fid, "events"),
        "homework_url": _feed_url(settings, fid, "homework"),
    }


@bp.route("/")
def index() -> ResponseReturnValue:
    rt = _runtime()
    try:
        ensure_ready(rt, background=_multithreaded())
    except Exception:
        log.exception("Startup failed")
        return jsonify({"error": "Service temporarily unavailable"}), 503
    return jsonify(
        {
            "calendars": {
                login: _index_entry(rt.settings, login, c.name)
                for login, c in rt.state.children.items()
            }
        }
    )


# What an unavailable feed tells clients: ask again in five minutes, unless Librus said otherwise.
RETRY_AFTER_SECONDS = 300
STALE_WARNING = '110 - "Response is stale"'
_ICS_TYPE = "text/calendar; charset=utf-8"  # passed as content_type: Flask adds none
MAX_AGE_SECONDS = 900  # how long a client may reuse a feed without asking


def _unavailable(error: Exception) -> Response:
    hint = error.capped_retry_after if isinstance(error, RateLimited) else None
    return Response(
        "Service temporarily unavailable",
        status=503,
        headers={"Retry-After": str(hint or RETRY_AFTER_SECONDS)},
    )


@dataclass(frozen=True)
class _Feed:
    build: Callable[[Runtime, str, Reading, FeedFilter], bytes]
    label: str


_FEEDS = {
    "calendar": _Feed(get_ics, "Calendar"),
    "events": _Feed(get_events_ics, "Events calendar"),
    "homework": _Feed(get_homework_ics, "Homework calendar"),
}


def _ics_response(ics: bytes, headers: dict[str, str]) -> Response:
    """The feed with an ETag of its bytes; 304 when the client already has exactly these."""
    response = Response(ics, content_type=_ICS_TYPE, headers=headers)
    response.set_etag(hashlib.sha256(ics).hexdigest())
    response.cache_control.private = True
    response.cache_control.max_age = MAX_AGE_SECONDS
    response.make_conditional(request)
    return response


def _stale(ics: bytes) -> Response:
    return _ics_response(ics, {"Warning": STALE_WARNING})


def _requested_filter(kind: str) -> FeedFilter:
    """The filter in the query string; raises `FilterError`, also for a query that is not text.

    Percent-encoded bytes that are not UTF-8 become U+FFFD here, which the parser refuses.
    `request.args` would keep them as the text "%FF", a valid name that matches nothing.
    """
    try:
        query = request.query_string.decode()
    except UnicodeDecodeError:
        raise FilterError("query") from None
    pairs = parse_qsl(query, keep_blank_values=True, errors="replace")
    default_lang = _runtime().settings.feed_lang
    return parse_filter(MultiDict(pairs), kind, default_lang)


def _serve_feed(
    find_login: Callable[[Runtime], str | None], kind: str, filename: str
) -> ResponseReturnValue:
    """Serve one child's feed: fresh, else from stale data with a Warning, else 503. Never an
    empty one.

    Recovery from an expired token (API token, then portal token, then password) happens inside
    the API layer. When a feed cannot be built, the last good one is served if it is not older
    than `max_stale`.
    """
    try:
        feed_filter = _requested_filter(kind)
    except FilterError as e:
        return Response(f"Invalid filter: {e}", status=400)
    rt = _runtime()
    background = _multithreaded()
    # Made first, so that its time budget covers the login and the child list as well.
    reading = Reading(rt.cache, background=background)
    try:
        ensure_ready(rt, background=background)
    except Exception as e:
        log.exception("Auth error")
        return _unavailable(e)

    login = find_login(rt)
    if login is None:
        return Response("Not found", status=404)

    feed = _FEEDS[kind]
    try:
        ics = feed.build(rt, login, reading, feed_filter)
    except Exception as e:
        ref = child_ref(rt.settings, login)
        log.exception(f"{feed.label} build failed for {ref}")
        copy = (
            rt.state.feed_caches(kind).get(login)
            if feed_filter == FeedFilter()
            else rt.state.filtered.get((kind, login, feed_filter))
        )
        last = _last_good(rt, copy)
        if last is None or last[1] > rt.cache.max_stale:
            return _unavailable(e)
        log.warning(f"Serving stale {feed.label.lower()} cache for {ref}")
        return _stale(last[0])

    if reading.stale:
        return _stale(ics)
    disposition = f'attachment; filename="{filename}"'
    return _ics_response(ics, {"Content-Disposition": disposition})


@bp.route(
    "/feeds/<feed_id>/<any(calendar, events, homework):kind>.ics", endpoint="feed"
)
def serve_feed(**args: str) -> ResponseReturnValue:
    def find(rt: Runtime) -> str | None:
        children = rt.state.children
        ids = (c for c in children if feed_id(rt.settings, c) == args["feed_id"])
        return next(ids, None)

    return _serve_feed(find, args["kind"], f"{args['kind']}.ics")


@bp.route("/<login>/calendar.ics", defaults={"kind": "calendar"}, endpoint="calendar")
@bp.route("/<login>/events.ics", defaults={"kind": "events"}, endpoint="events")
def serve_alias(login: str, kind: str) -> ResponseReturnValue:
    """The address from before feed ids; subscriptions already use it."""
    suffix = "-events" if kind == "events" else ""
    return _serve_feed(
        lambda rt: login if login in rt.state.children else None,
        kind,
        f"{login}{suffix}.ics",
    )


def _child_health(rt: Runtime, login: str, name: str) -> dict[str, object]:
    health: dict[str, object] = {"name": name}
    for feed, kind in (
        ("timetable", "calendar"),
        ("events", "events"),
        ("homework", "homework"),
    ):
        last = _last_good(rt, rt.state.feed_caches(kind).get(login))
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
    token = _given_token()
    secret = rt.settings.access_token
    authenticated = bool(secret) and token_matches(token, secret)

    if authenticated:
        return jsonify(_diagnostics(rt))

    return jsonify({"status": "ok"})
