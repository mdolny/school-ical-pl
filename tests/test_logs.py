"""AC3.2: no token reaches gunicorn's logs."""

import logging
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
_REAL_CONNECT = socket.socket.connect  # read before the autouse fixture blocks sockets
SECRET = "synthetic-secret-token"


def _filtered(msg, args=(), exc_info=None):
    from school_ical_pl.web.logs import RedactTokens

    record = logging.LogRecord("t", logging.ERROR, __file__, 1, msg, args, exc_info)
    original = dict(record.__dict__)
    result = RedactTokens().filter(record)
    assert record.__dict__ == original  # the input is not mutated
    return logging.Formatter().format(result)


@pytest.mark.parametrize(
    ("msg", "args", "expected"),
    [
        (
            f"'GET /a.ics?token={SECRET} HTTP/1.1'",
            (),
            "'GET /a.ics?token=*** HTTP/1.1'",
        ),
        (
            f"/a.ics?types=exam&TOKEN={SECRET}&x=%s",
            (),
            "/a.ics?types=exam&TOKEN=***&x=%s",
        ),
        ("%s %s", ("GET", f"/a.ics?token={SECRET}\x85tail"), "GET /a.ics?token=***"),
        (
            '"%(r)s"',
            ({"r": f"GET /?token={SECRET} HTTP/1.1"},),
            '"GET /?token=*** HTTP/1.1"',
        ),
        ("Booting worker with pid: %s", (7,), "Booting worker with pid: 7"),
        # The app decodes the key, so an encoded one carries the real token.
        (f"/a.ics?%74oken={SECRET}&x=1", (), "/a.ics?%74oken=***&x=1"),
        (f"/a.ics?x=1&tok%65n={SECRET}", (), "/a.ics?x=1&tok%65n=***"),
        (f"/a.ics?x=1;token={SECRET}", (), "/a.ics?x=1;token=***"),
        (f"/a.ics;token={SECRET}", (), "/a.ics;token=***"),
        (f"/a.ics?token=a;{SECRET}", (), "/a.ics?token=***"),
        (f"token={SECRET}", (), "token=***"),  # the access log's query string atom
        (f"access_token={SECRET}", (), "access_token=***"),
        (f'"Bearer {SECRET}" 200', (), '"Bearer *** 200'),
        (f"authorization: bearer  {SECRET}", (), "authorization: bearer  ***"),
        ("/a.ics?types=exam&x=%74", (), "/a.ics?types=exam&x=%74"),
    ],
)
def test_the_filter_redacts_the_token(msg, args, expected):
    assert _filtered(msg, args) == expected


def test_the_filter_redacts_a_traceback():
    try:
        raise ValueError(f"bad url /a.ics?token={SECRET}")
    except ValueError:
        text = _filtered("Error handling request", exc_info=sys.exc_info())

    assert "ValueError: bad url /a.ics?token=***" in text
    assert SECRET not in text


def _wait_for_port(process, log: Path) -> int:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and process.poll() is None:
        text = log.read_text(encoding="utf-8") if log.exists() else ""
        if "Listening at: " in text and "Booting worker" in text:
            return int(text.split("Listening at: http://127.0.0.1:")[1].split()[0])
        time.sleep(0.05)
    pytest.fail("gunicorn did not start")


def _send(port: int, request_line: bytes) -> bytes:
    with socket.socket() as client:
        client.settimeout(10)
        client.connect(("127.0.0.1", port))
        client.sendall(
            request_line + b"\r\nHost: localhost\r\nConnection: close\r\n\r\n"
        )
        return b"".join(iter(lambda: client.recv(4096), b""))


def test_gunicorn_logs_no_token(monkeypatch, tmp_path):
    monkeypatch.setattr(socket.socket, "connect", _REAL_CONNECT)  # loopback only
    log = tmp_path / "gunicorn.log"
    env = {
        "PYTHONPATH": str(ROOT / "src"),
        "LIBRUS_EMAIL": "parent@example.invalid",
        "LIBRUS_PASS": "x",
        "REQUIRE_AUTH": "false",
        "HTTPS_PROXY": "http://127.0.0.1:9",  # nothing may leave this machine
    }
    command = [sys.executable, "-m", "gunicorn", "-c", "gunicorn.conf.py"]
    command += ["-k", "gthread", "--threads", "2", "-b", "127.0.0.1:0"]
    command += ["--error-logfile", str(log), "--access-logfile", str(log)]
    command += ["--graceful-timeout", "5", "--preload", "app:app"]
    query = f"/events.ics?token={SECRET}&subjects=".encode()

    process = subprocess.Popen(command, cwd=ROOT, env=env)
    try:
        port = _wait_for_port(process, log)
        rejected = _send(port, b"GET " + query + "Język".encode() + b" HTTP/1.1")
        served = _send(port, f"GET /health?token={SECRET} HTTP/1.1".encode())
        _send(port, f"GET /health?%74oken={SECRET} HTTP/1.1".encode())
    finally:
        process.terminate()
        process.wait(timeout=30)
    text = log.read_text(encoding="utf-8")

    assert rejected.startswith(b"HTTP/1.1 400")
    assert served.startswith(b"HTTP/1.1 200")
    assert (
        "Invalid request from ip=127.0.0.1" in text
    )  # the line that carried the token
    assert '"GET /health?token=*** HTTP/1.1" 200' in text
    assert '"GET /health?%74oken=*** HTTP/1.1" 200' in text
    assert SECRET not in text
