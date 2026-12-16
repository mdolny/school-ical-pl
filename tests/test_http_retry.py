"""GET retries. These drive the real urllib3 retry logic: only the wire is replaced."""

import io
import logging
import time

import pytest
import requests
from urllib3.connectionpool import HTTPConnectionPool
from urllib3.exceptions import ReadTimeoutError
from urllib3.response import HTTPResponse

from school_ical_pl.http import GET_TIMEOUT_SECONDS, GET_TRIES, get

URL = "https://api.librus.example.invalid/2.0/HomeWorks"
TIMEOUT = "timeout"


class Wire:
    """Stands in for one HTTP exchange; `answers` are TIMEOUT or (status, headers)."""

    def __init__(self):
        self.answers = []
        self.methods = []
        self.sleeps = []

    def make_request(self, pool, conn, method, url, **kwargs):
        self.methods.append(method)
        answer = self.answers.pop(0)
        if answer == TIMEOUT:
            raise ReadTimeoutError(pool, url, "Read timed out")
        status, headers = answer
        return HTTPResponse(
            body=io.BytesIO(b"{}"),
            status=status,
            headers=headers,
            preload_content=False,
        )


@pytest.fixture
def wire(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(name, raising=False)
    fake = Wire()
    monkeypatch.setattr(
        HTTPConnectionPool,
        "_make_request",
        lambda pool, *args, **kwargs: fake.make_request(pool, *args, **kwargs),
    )
    monkeypatch.setattr(time, "sleep", fake.sleeps.append)
    return fake


def _get():
    return get(URL, headers={"User-Agent": "test"})


@pytest.mark.parametrize(
    "failure", [TIMEOUT, (500, {}), (502, {}), (503, {}), (504, {})]
)
def test_timeouts_and_server_errors_are_tried_three_times_with_backoff(wire, failure):
    wire.answers = [failure, failure, (200, {})]

    assert _get().status_code == 200
    assert wire.methods == ["GET"] * 3
    assert wire.sleeps == [1.0]  # urllib3: no wait before the first retry


def test_three_tries_of_two_hung_calls_fit_in_the_server_timeout():
    """gunicorn kills a worker after 120 s (Dockerfile), and its cache goes with it."""
    assert 2 * (GET_TRIES * GET_TIMEOUT_SECONDS + 1) < 120


def test_retrying_does_not_put_the_url_in_the_logs(wire, caplog):
    caplog.set_level(logging.DEBUG)
    wire.answers = [TIMEOUT, (503, {}), (200, {})]

    _get()

    assert "/2.0/HomeWorks" not in caplog.text


def test_a_timeout_that_never_ends_raises_after_three_tries(wire):
    wire.answers = [TIMEOUT] * 3

    with pytest.raises(requests.RequestException):
        _get()

    assert len(wire.methods) == 3


def test_a_server_error_that_never_ends_returns_the_last_answer(wire):
    wire.answers = [(500, {})] * 3

    assert _get().status_code == 500
    assert len(wire.methods) == 3


@pytest.mark.parametrize("status", [429, 503])
def test_a_short_retry_after_is_waited_out(wire, status):
    wire.answers = [(status, {"Retry-After": "7"}), (200, {})]

    assert _get().status_code == 200
    assert wire.sleeps == [7]


@pytest.mark.parametrize(
    "answer",
    [
        (429, {"Retry-After": "11"}),
        (503, {"Retry-After": "3600"}),
        (503, {"Retry-After": "soon"}),
        (429, {}),
        (401, {}),
        (403, {}),
        (404, {}),
    ],
    ids=["long-429", "long-503", "unreadable", "bare-429", "401", "403", "404"],
)
def test_anything_else_is_not_retried_inside_the_request(wire, answer):
    wire.answers = [answer]

    assert _get().status_code == answer[0]
    assert (len(wire.methods), wire.sleeps) == (1, [])
