"""The application factory."""

import time
from collections.abc import Callable

from flask import Flask

from school_ical_pl.config import Settings
from school_ical_pl.portal import Runtime, load_children, portal_auth
from school_ical_pl.web.routes import bp


def create_app(
    settings: Settings, *, clock: Callable[[], float] = time.monotonic
) -> Flask:
    """Build an app around `settings`. It touches neither the network nor the environment.

    `clock` is the monotonic clock behind every cache and token age; tests pass a fake one.
    """
    if settings.require_auth and not settings.access_token:
        raise ValueError("access_token is required when require_auth is true")
    app = Flask("school_ical_pl")
    app.extensions["school_ical_pl"] = Runtime(settings=settings, clock=clock)
    app.register_blueprint(bp)
    return app


def warm_up(app: Flask) -> None:
    """Log in and load the child accounts now instead of on the first request (dev server only)."""
    rt: Runtime = app.extensions["school_ical_pl"]
    portal_auth(rt)
    load_children(rt)
