"""What a request handler needs from the running app."""

from flask import current_app, request

from school_ical_pl.portal import Runtime


def runtime() -> Runtime:
    rt: Runtime = current_app.extensions["school_ical_pl"]
    return rt


def multithreaded() -> bool:
    """Whether the server can refresh in the background; one sync worker refreshes inline."""
    return bool(request.environ.get("wsgi.multithread"))
