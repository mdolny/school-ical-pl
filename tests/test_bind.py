"""T7, security M2: with REQUIRE_AUTH=false nothing is served beyond loopback."""

import dataclasses
import json
import runpy
import socket
import subprocess
import sys
import types
from pathlib import Path

import pytest
from conftest import TEST_SETTINGS

from school_ical_pl.web.app import create_app
from school_ical_pl.web.bind import check_bind, dev_server_host

ROOT = Path(__file__).parent.parent


@pytest.mark.parametrize(
    "address",
    [("127.0.0.1", 8080), ("127.1.2.3", 80), ("::1", 8080, 0, 0), "/run/app.sock"],
)
def test_loopback_and_unix_sockets_are_fine_without_auth(address):
    check_bind(False, [address])


@pytest.mark.parametrize(
    "addresses",
    [
        [("0.0.0.0", 8080)],
        [("::", 8080, 0, 0)],
        [("192.168.1.10", 8080)],
        [("127.0.0.1", 8080), ("0.0.0.0", 8081)],
        [("not-an-address", 1)],
        [],
    ],
)
def test_anything_else_is_refused_without_auth_and_fine_with_it(addresses):
    with pytest.raises(RuntimeError, match="REQUIRE_AUTH=false"):
        check_bind(False, addresses)

    check_bind(True, addresses)


def test_the_dev_server_listens_on_loopback_only_without_auth():
    assert dev_server_host(False) == "127.0.0.1"
    assert dev_server_host(True) == "0.0.0.0"


def test_an_app_without_auth_warns_loudly(caplog):
    create_app(dataclasses.replace(TEST_SETTINGS, require_auth=False, access_token=""))

    assert [r.levelname for r in caplog.records] == ["WARNING"]
    assert "REQUIRE_AUTH=false" in caplog.text


def _server(*names):
    listeners = [
        types.SimpleNamespace(sock=types.SimpleNamespace(getsockname=lambda n=n: n))
        for n in names
    ]
    return types.SimpleNamespace(LISTENERS=listeners)


@pytest.mark.parametrize(("required", "refused"), [("false", True), ("true", False)])
def test_the_gunicorn_hook_checks_the_sockets_it_listens_on(
    monkeypatch, required, refused
):
    monkeypatch.setenv("REQUIRE_AUTH", required)
    hook = runpy.run_path(str(ROOT / "gunicorn.conf.py"))["when_ready"]
    server = _server(("0.0.0.0", 8080))

    if refused:
        with pytest.raises(RuntimeError):
            hook(server)
    else:
        hook(server)


def test_gunicorn_really_refuses_to_start_on_all_interfaces_without_auth():
    with socket.socket() as probe:  # only to pick a free port; nothing connects
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {
        "PYTHONPATH": str(ROOT / "src"),
        "LIBRUS_EMAIL": "parent@example.invalid",
        "LIBRUS_PASS": "x",
        "REQUIRE_AUTH": "false",
    }
    command = [sys.executable, "-m", "gunicorn", "-c", "gunicorn.conf.py"]
    command += ["-b", f"0.0.0.0:{port}", "--preload", "app:app"]

    result = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode != 0
    assert "REQUIRE_AUTH=false" in result.stderr


def test_the_image_loads_the_gunicorn_hook():
    lines = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
    command = json.loads(
        next(x for x in lines if x.startswith("CMD ")).split(" ", 1)[1]
    )

    assert "COPY app.py gunicorn.conf.py ./" in lines
    assert command[command.index("-c") + 1] == "gunicorn.conf.py"


def test_gunicorn_opens_no_control_socket():
    assert (
        runpy.run_path(str(ROOT / "gunicorn.conf.py"))["control_socket_disable"] is True
    )
