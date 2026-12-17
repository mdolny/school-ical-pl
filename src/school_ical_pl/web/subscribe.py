"""The subscribe page (AC6.1, AC6.2): each child's feeds as links and QR codes.

Read-only and behind ACCESS_TOKEN, taken from `Authorization: Bearer` or from a small form that
sets a signed cookie. That token is never in a URL, a log line or the page, and there is no form
for Librus credentials. Every response forbids caching, referrers, framing and outside resources.
"""

import base64
import hashlib
import logging
import time
from dataclasses import dataclass
from importlib import resources

import segno
from flask import (
    Blueprint,
    Response,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue
from markupsafe import Markup

from school_ical_pl.config import SHARED, Settings
from school_ical_pl.i18n import LANGUAGES, PageLabels, page_labels
from school_ical_pl.links import (
    feed_id,
    feed_token,
    session_is_valid,
    session_value,
    token_matches,
)
from school_ical_pl.portal import Runtime, ensure_ready
from school_ical_pl.web.runtime import multithreaded, runtime

log = logging.getLogger(__name__)

NAME = "subscribe"
bp = Blueprint(NAME, __name__, template_folder="templates")

COOKIE = "subscribe_session"
SESSION_SECONDS = 12 * 60 * 60
MAX_FORM_BYTES = 4096
RETRY_AFTER_SECONDS = 300
_FILTER_EXAMPLES = (
    "types=exam,quiz",
    "subjects=Matematyka,Fizyka",
    "cancelled=strike",
    "reminder=1d@18:00",
    "lang=en",
)


def _asset(name: str) -> Markup:
    """A file of this package, inlined as it is; the policy names it by its hash."""
    path = resources.files(__package__) / "templates" / name
    return Markup(path.read_text(encoding="utf-8"))


def _source_hash(source: str) -> str:
    digest = hashlib.sha256(source.encode()).digest()
    return f"'sha256-{base64.b64encode(digest).decode()}'"


_STYLE = _asset("subscribe.css")
_SCRIPT = _asset("subscribe.js")
_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "; ".join(
        (
            "default-src 'none'",
            f"style-src {_source_hash(_STYLE)}",
            f"script-src {_source_hash(_SCRIPT)}",
            "img-src data:",
            "form-action 'self'",
            "base-uri 'none'",
            "frame-ancestors 'none'",
        )
    ),
}


@dataclass(frozen=True)
class _Link:
    title: str
    https_url: str
    webcal_url: str
    qr: Markup


@bp.after_request
def _protect(response: Response) -> Response:
    response.headers.update(_HEADERS)
    return response


def _language(settings: Settings) -> str:
    """`?lang=` when it is one the page has, else FEED_LANG (Polish unless set)."""
    try:
        asked = request.args.get("lang", "")
    except UnicodeDecodeError:
        asked = ""
    return asked if asked in LANGUAGES else settings.feed_lang


def _bearer() -> str | None:
    scheme, _, given = request.headers.get("Authorization", "").partition(" ")
    return given.strip() if scheme.lower() == "bearer" else None


def _signed_in(settings: Settings) -> bool:
    if not settings.access_token:
        return True  # REQUIRE_AUTH=false only, on loopback
    given = _bearer()
    if given is not None:
        return token_matches(given, settings.access_token)
    return session_is_valid(settings, request.cookies.get(COOKIE, ""), time.time())


def _is_https() -> bool:
    """Also behind a TLS proxy. A forged header only makes the sender's own cookie stricter."""
    forwarded = request.headers.get("X-Forwarded-Proto", "").split(",")[0]
    return request.is_secure or forwarded.strip().lower() == "https"


def _render(lang: str, view: str, status: int = 200, **context: object) -> Response:
    body = render_template(
        "subscribe.html",
        t=page_labels(lang),
        lang=lang,
        languages=LANGUAGES,
        view=view,
        style=_STYLE,
        script=_SCRIPT,
        **context,
    )
    return make_response(body, status)


def _sign_in_form(lang: str, *, failed: bool) -> Response:
    response = _render(lang, "sign-in", 401, failed=failed)
    response.headers["WWW-Authenticate"] = "Bearer"
    return response


def _link(settings: Settings, fid: str, kind: str, title: str) -> _Link:
    """The feed's address on the host this page was opened on. Always TLS: it holds a token."""
    token = feed_token(settings, fid, kind) or None  # None: auth is off, no query
    path = url_for("school_ical_pl.feed", feed_id=fid, kind=kind, token=token)
    address = f"{request.host}{path}"
    webcal_url = f"webcal://{address}"
    qr = segno.make(webcal_url, error="m").svg_inline(
        dark="#000", light="#fff", omitsize=True, border=4
    )
    return _Link(title, f"https://{address}", webcal_url, Markup(qr))


def _children(rt: Runtime, t: PageLabels) -> list[tuple[str, list[_Link]]]:
    feeds = (
        ("calendar", t.calendar_feed),
        ("events", t.events_feed),
        ("homework", t.homework_feed),
    )
    return [
        (
            child.name,
            [
                _link(rt.settings, feed_id(rt.settings, login), kind, title)
                for kind, title in feeds
            ],
        )
        for login, child in rt.state.children.items()
    ]


@bp.get("/subscribe")
def page() -> ResponseReturnValue:
    rt = runtime()
    lang = _language(rt.settings)
    if not _signed_in(rt.settings):
        return _sign_in_form(lang, failed=_bearer() is not None)
    if rt.settings.access_token and rt.settings.feed_tokens_mode == SHARED:
        return _render(lang, "shared")  # its links would hold ACCESS_TOKEN
    try:
        ensure_ready(rt, background=multithreaded())
    except Exception:
        log.exception("Startup failed")
        response = _render(lang, "unavailable", 503)
        response.headers["Retry-After"] = str(RETRY_AFTER_SECONDS)
        return response
    return _render(
        lang,
        "feeds",
        children=_children(rt, page_labels(lang)),
        filter_examples=_FILTER_EXAMPLES,
        first_separator="&" if rt.settings.access_token else "?",
    )


@bp.post("/subscribe")
def sign_in() -> ResponseReturnValue:
    settings = runtime().settings
    lang = _language(settings)
    target = url_for("subscribe.page", lang=lang)
    if not settings.access_token:
        return redirect(target, 303)
    request.max_content_length = MAX_FORM_BYTES
    if not token_matches(request.form.get("token", ""), settings.access_token):
        return _sign_in_form(lang, failed=True)
    response = redirect(target, 303)
    response.set_cookie(
        COOKIE,
        session_value(settings, int(time.time()) + SESSION_SECONDS),
        max_age=SESSION_SECONDS,
        path=url_for("subscribe.page"),
        secure=_is_https(),
        httponly=True,
        samesite="Strict",
    )
    return response
