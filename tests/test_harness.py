"""The harness itself: no real network, and a frozen clock that does not depend on the machine."""

import socket
from datetime import datetime

import pytest
import requests
from conftest import auth


def test_real_network_access_is_blocked():
    with pytest.raises((RuntimeError, requests.ConnectionError)):
        requests.get("https://portal.librus.pl/", timeout=1)
    with pytest.raises(RuntimeError, match="blocked"):
        socket.create_connection(("127.0.0.1", 9))


def test_an_unmocked_librus_call_fails_instead_of_reaching_out(
    client, librus, frozen_time, clock
):
    # Nothing is registered: the first portal call must fail, and the route answers 503.
    assert client.get(auth("/")).status_code == 503
    assert len(librus.mock.calls) == 1


def test_the_frozen_clock_is_the_same_wherever_the_tests_run(frozen_time):
    from zoneinfo import ZoneInfo

    assert (
        datetime.now(ZoneInfo("Europe/Warsaw")).isoformat()
        == "2026-03-04T10:00:00+01:00"
    )
