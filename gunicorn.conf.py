"""Gunicorn hook: with REQUIRE_AUTH=false, refuse to serve on anything but loopback.

It looks at the sockets gunicorn really listens on, however they were configured. `when_ready`
runs before any worker starts, so nothing is served before the check.
"""

import os
from typing import Any

from school_ical_pl.config import auth_required
from school_ical_pl.web.bind import check_bind
from school_ical_pl.web.logs import RedactTokens

# gunicorn 25.1+ opens a control socket (worker count, reload) under $HOME by default. Not used
# here: the cache needs exactly one worker, and the image's user has no writable home.
control_socket_disable = True


def on_starting(server: Any) -> None:
    for logger in (server.log.error_log, server.log.access_log):
        logger.addFilter(RedactTokens())


def when_ready(server: Any) -> None:
    check_bind(
        auth_required(os.environ),
        [listener.sock.getsockname() for listener in server.LISTENERS],
    )
