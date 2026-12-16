"""What can go wrong talking to Librus, as one small hierarchy, and how HTTP results map onto it.

Messages name the step and the failure kind only. They never carry a URL, a redirect `Location`, a
token or a response body, because these errors are logged (and a chained `requests` error would put
the full URL, with login ids and codes, into the log; so those are raised `from None`).
"""

from collections.abc import Callable

import requests

from school_ical_pl.models import JsonObject

# The longest we obey a server's Retry-After; a larger value would take the feed out for too long.
RETRY_AFTER_CAP = 3600


class UpstreamError(Exception):
    """Base class: Librus did not give us what we asked for."""


class UpstreamUnavailable(UpstreamError):
    """Timeout, connection error or 5xx. Retrying later may work; logging in again will not help."""


class Unreachable(UpstreamUnavailable):
    """No answer at all (timeout, connection error): the next call would probably hang too."""


class RateLimited(UpstreamUnavailable):
    """HTTP 429. Handled like `UpstreamUnavailable`; `retry_after` is the server's hint in seconds."""

    def __init__(self, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after

    @property
    def capped_retry_after(self) -> int | None:
        """The hint to act on, at most `RETRY_AFTER_CAP`; None when there is no usable one."""
        return min(self.retry_after, RETRY_AFTER_CAP) if self.retry_after else None


class OutOfTime(UpstreamUnavailable):
    """This request has used up its time for upstream calls, so this one was not sent."""


class TokenExpired(UpstreamError):
    """HTTP 401: the token we sent is no longer accepted. The token ladder deals with it."""


class AuthFailed(UpstreamError):
    """The password login was refused. Repeating it is pointless and risks locking the account."""


class CircuitOpen(AuthFailed):
    """A password login was not even tried because earlier ones failed (the breaker is open)."""


class PortalChanged(UpstreamError):
    """The portal no longer looks the way this code expects (no redirect code, missing JSON keys).

    The message names the failed step; printed, it carries the PORTAL_CHANGED log tag.
    """

    def __str__(self) -> str:  # not in the message itself: a copy would tag it twice
        return f"PORTAL_CHANGED {super().__str__()}"


class FeatureUnavailable(UpstreamError):
    """HTTP 403 or 404 on an endpoint: the school or account may not offer it."""


def send(what: str, request: Callable[[], requests.Response]) -> requests.Response:
    """Run one HTTP call; a network failure becomes `Unreachable` without the URL."""
    try:
        return request()
    except requests.RequestException as e:
        raise Unreachable(f"{what}: {type(e).__name__}") from None


def _retry_after(resp: requests.Response) -> int | None:
    value = resp.headers.get("Retry-After", "")
    return int(value) if value.isascii() and value.isdigit() else None


def check_status(resp: requests.Response, what: str) -> None:
    """Raise the matching `UpstreamError` for an HTTP error status; do nothing for a success."""
    status = resp.status_code
    if status < 400:
        return
    message = f"{what}: HTTP {status}"
    if status == 401:
        raise TokenExpired(message)
    if status in (403, 404):
        raise FeatureUnavailable(message)
    if status == 429:
        raise RateLimited(message, _retry_after(resp))
    if status >= 500:
        raise UpstreamUnavailable(message)
    raise UpstreamError(message)


def json_object(resp: requests.Response, what: str) -> JsonObject:
    """The response body as a JSON object; anything else means the portal changed."""
    try:
        data = resp.json()
    except ValueError:
        raise PortalChanged(f"{what}: the response is not JSON") from None
    if not isinstance(data, dict):
        raise PortalChanged(f"{what}: the response is not a JSON object")
    return data
