"""The application factory."""

import logging
import time
from collections.abc import Callable

from flask import Flask

from school_ical_pl.config import Settings
from school_ical_pl.portal import Runtime, ensure_ready, portal_auth
from school_ical_pl.web import subscribe
from school_ical_pl.web.routes import bp

log = logging.getLogger(__name__)


def create_app(
    settings: Settings, *, clock: Callable[[], float] = time.monotonic
) -> Flask:
    """Build an app around `settings`. It touches neither the network nor the environment.

    `clock` is the monotonic clock behind every cache and token age; tests pass a fake one.
    """
    problem = settings.problem()
    if problem:
        raise ValueError(problem)
    if not settings.require_auth:
        log.warning("REQUIRE_AUTH=false: for local development only, on loopback")
    app = Flask("school_ical_pl")
    app.extensions["school_ical_pl"] = Runtime(settings=settings, clock=clock)
    app.register_blueprint(bp)
    app.register_blueprint(subscribe.bp)
    return app


def warm_up(app: Flask) -> None:
    """Log in and load the child accounts now instead of on the first request (dev server only)."""
    rt: Runtime = app.extensions["school_ical_pl"]
    portal_auth(rt)
    ensure_ready(rt)
