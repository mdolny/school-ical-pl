"""Gunicorn hook: with REQUIRE_AUTH=false, refuse to serve on anything but loopback.

It looks at the sockets gunicorn really listens on, however they were configured. `when_ready`
runs before any worker starts, so nothing is served before the check.
"""

import os
from typing import Any

from school_ical_pl.config import auth_required
from school_ical_pl.web.bind import check_bind


def when_ready(server: Any) -> None:
    check_bind(
        auth_required(os.environ),
        [listener.sock.getsockname() for listener in server.LISTENERS],
    )
