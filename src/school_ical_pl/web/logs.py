"""Keeps access tokens out of gunicorn's logs (AC3.2).

gunicorn logs the whole request line when it rejects a request (an unencoded non-ASCII URL, for
one), the URI when a request handler fails, and every request if the access log is on.
"""

import copy
import logging
import re

# A token ends at the next parameter or at the space before the HTTP version.
_TOKEN = re.compile(r"(token=)[^& \t\r\n]*", re.IGNORECASE)


def _redact(text: str) -> str:
    return _TOKEN.sub(r"\1***", text)


class RedactTokens(logging.Filter):
    """Replaces a record by one without tokens, in the message and in the traceback."""

    def filter(self, record: logging.LogRecord) -> logging.LogRecord:
        clean = copy.copy(record)
        clean.msg = _redact(record.getMessage())
        clean.args = ()
        if record.exc_info:
            trace = logging.Formatter().formatException(record.exc_info)
            clean.exc_text = _redact(trace)
            clean.exc_info = None  # so that no handler formats the raw exception again
        return clean
