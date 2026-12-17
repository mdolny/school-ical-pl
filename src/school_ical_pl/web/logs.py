"""Keeps access tokens out of gunicorn's logs (AC3.2).

gunicorn logs the whole request line when it rejects a request (an unencoded non-ASCII URL, for
one), the URI when a request handler fails, and every request if the access log is on.
"""

import copy
import logging
import re
from urllib.parse import unquote

# A key starts after a delimiter. The lookbehind also keeps the search linear on a long line.
_KEY_CHAR = r"[^?&;=\s\"']"
_KEY = re.compile(rf"(?<!{_KEY_CHAR})({_KEY_CHAR}+)=")
# A token ends at the next parameter or at the space before the HTTP version.
_VALUE_END = re.compile(r"[& \t\r\n]")
_BEARER = re.compile(r"(Bearer[ \t]+)[^ \t\r\n]+", re.IGNORECASE)


def _redact_tokens(text: str) -> str:
    """Hide the value of every `...token=`; the key may be percent-encoded, as the app decodes it."""
    parts: list[str] = []
    done = 0
    for key in _KEY.finditer(text):
        if key.start() < done or not unquote(key[1]).lower().endswith("token"):
            continue
        end = _VALUE_END.search(text, key.end())
        parts += [text[done : key.end()], "***"]
        done = end.start() if end else len(text)
    return "".join([*parts, text[done:]])


def _redact(text: str) -> str:
    return _BEARER.sub(r"\1***", _redact_tokens(text))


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
