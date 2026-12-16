"""GETs to Librus with retries (architecture 3.2). Only GET: a login POST is never sent twice."""

import logging
from types import TracebackType
from typing import Self

import requests
from requests.adapters import HTTPAdapter
from urllib3 import BaseHTTPResponse
from urllib3.connectionpool import ConnectionPool
from urllib3.exceptions import InvalidHeader, MaxRetryError, ResponseError
from urllib3.util.retry import Retry

GET_TRIES = 3
BACKOFF_SECONDS = 0.5  # urllib3: no wait before the first retry, then 1 s
# Per try. A request can wait out two hung calls (child list, then a feed section) and must still
# end inside gunicorn's 120 s, or the worker is killed and its cache with it.
GET_TIMEOUT_SECONDS = 15
# A request does not sleep longer than this for a Retry-After; a longer one goes to the client
# (503 + Retry-After) and pauses the cache refresh instead.
MAX_RETRY_WAIT_SECONDS = 10
_RETRIED_STATUSES = (500, 502, 503, 504)  # 429 is retried only when it says how long
# urllib3 names the URL (with the child's login in it) when it retries; the app's logs never do.
_URL_LINES = ("Incremented Retry", "Retrying (", "Retry: ")


def _without_url_lines(record: logging.LogRecord) -> bool:
    return not str(record.msg).startswith(_URL_LINES)


for _name in ("urllib3.util.retry", "urllib3.connectionpool"):
    logging.getLogger(_name).addFilter(_without_url_lines)


class _GetRetry(Retry):
    """urllib3's `Retry`, giving up at once when the server asks for a long wait."""

    def increment(
        self,
        method: str | None = None,
        url: str | None = None,
        response: BaseHTTPResponse | None = None,
        error: Exception | None = None,
        _pool: ConnectionPool | None = None,
        _stacktrace: TracebackType | None = None,
    ) -> Self:
        if response is not None and self._wait_is_too_long(response):
            reason = ResponseError("Retry-After is too long to wait for")
            raise MaxRetryError(_pool, url or "", reason)  # type: ignore[arg-type]
        return super().increment(method, url, response, error, _pool, _stacktrace)

    def _wait_is_too_long(self, response: BaseHTTPResponse) -> bool:
        try:
            wait = self.get_retry_after(response)
        except InvalidHeader:
            return True
        return wait is not None and wait > MAX_RETRY_WAIT_SECONDS


def _retry_policy() -> Retry:
    return _GetRetry(
        total=GET_TRIES - 1,
        backoff_factor=BACKOFF_SECONDS,
        status_forcelist=_RETRIED_STATUSES,
        allowed_methods=frozenset({"GET"}),
        raise_on_status=False,  # the last answer is returned and check_status names it
    )


def get(
    url: str, *, headers: dict[str, str], timeout: float = GET_TIMEOUT_SECONDS
) -> requests.Response:
    """GET with up to three tries for timeouts, connection errors, 5xx and a short Retry-After."""
    with requests.Session() as session:
        session.mount("https://", HTTPAdapter(max_retries=_retry_policy()))
        return session.get(url, headers=headers, timeout=timeout)
