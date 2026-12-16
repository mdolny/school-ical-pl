"""T2: Settings, the create_app factory, no import-time side effects, and the app.py shim."""

import importlib.util
import itertools
import json
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from conftest import LOGIN, TEST_ACCESS_TOKEN, TEST_SETTINGS, FakeClock, auth
from flask import Flask

from school_ical_pl.config import Settings
from school_ical_pl.web.app import create_app, warm_up

ROOT = Path(__file__).parent.parent
MINIMAL_ENV = {
    "LIBRUS_EMAIL": "parent@example.invalid",
    "LIBRUS_PASS": "x",
    "ACCESS_TOKEN": TEST_ACCESS_TOKEN,
}


# --- Settings -------------------------------------------------------------------------------------


def test_settings_from_env_has_the_defaults_the_app_always_had():
    settings = Settings.from_env(MINIMAL_ENV)

    assert settings.librus_email == "parent@example.invalid"
    assert settings.cache_ttl == 1800
    assert settings.weeks_ahead == 4
    assert settings.tz == ZoneInfo("Europe/Warsaw")
    assert settings.uid_domain == "school-ical-pl.invalid"
    assert settings.require_auth is True


def test_settings_from_env_reads_every_variable():
    settings = Settings.from_env(
        {
            **MINIMAL_ENV,
            "CACHE_TTL_SECONDS": "3600",
            "WEEKS_AHEAD": "2",
            "TIMEZONE": "Europe/London",
            "UID_DOMAIN": "cal.example.test",
            "REQUIRE_AUTH": "false",
            "ACCESS_TOKEN": "",
        }
    )

    assert (settings.cache_ttl, settings.weeks_ahead) == (3600, 2)
    assert settings.tz == ZoneInfo("Europe/London")
    assert settings.uid_domain == "cal.example.test"
    assert (settings.require_auth, settings.access_token) == (False, "")


def test_settings_from_env_reads_the_process_environment_by_default(monkeypatch):
    for name, value in MINIMAL_ENV.items():
        monkeypatch.setenv(name, value)

    assert Settings.from_env().librus_pass == "x"


def test_settings_do_not_print_secrets():
    text = repr(
        Settings.from_env(
            {**MINIMAL_ENV, "LIBRUS_PASS": "hunter2", "ACCESS_TOKEN": "s3cret-" * 5}
        )
    )

    assert "hunter2" not in text and "s3cret" not in text


def test_settings_are_immutable():
    with pytest.raises(AttributeError):
        TEST_SETTINGS.weeks_ahead = 9  # type: ignore[misc]


# --- create_app -----------------------------------------------------------------------------------


def test_create_app_builds_a_flask_app_from_fake_settings_without_touching_the_network():
    # the autouse fixture blocks sockets, so a network call here would fail the test
    app = create_app(TEST_SETTINGS)

    assert isinstance(app, Flask)


def test_create_app_refuses_required_auth_without_a_token():
    fake = Settings(
        librus_email="a@example.invalid", librus_pass="x", require_auth=True
    )

    with pytest.raises(ValueError, match="access_token"):
        create_app(fake)


def test_fake_settings_drive_the_feeds(librus, frozen_time, clock):
    fake = Settings(
        librus_email="a@example.invalid",
        librus_pass="x",
        access_token=TEST_ACCESS_TOKEN,
        weeks_ahead=1,
        uid_domain="fake.example.test",
        feed_tokens_mode="shared",
    )
    http = create_app(fake, clock=clock.monotonic).test_client()
    librus.add_all()

    response = http.get(auth(f"/{LOGIN}/calendar.ics"))

    assert response.status_code == 200
    assert librus.calls_to("Timetables") == 1
    assert b"@fake.example.test" in response.data


def test_two_apps_do_not_share_state(librus, frozen_time):
    first = create_app(TEST_SETTINGS, clock=FakeClock().monotonic).test_client()
    second = create_app(TEST_SETTINGS, clock=FakeClock().monotonic).test_client()
    librus.add_all()

    first.get(auth(f"/{LOGIN}/calendar.ics"))
    health = second.get(auth("/health")).get_json()

    assert health["upstream_auth"] is False
    assert health["children"] == {}


def test_an_app_has_its_own_clock(librus, frozen_time):
    clock = FakeClock()
    http = create_app(TEST_SETTINGS, clock=clock.monotonic).test_client()
    librus.add_all()

    http.get(auth(f"/{LOGIN}/calendar.ics"))
    clock.advance(TEST_SETTINGS.cache_ttl + 1)
    http.get(auth(f"/{LOGIN}/calendar.ics"))

    assert librus.calls_to("Timetables") == 8


def test_warm_up_logs_in_and_loads_the_children_before_the_first_request(librus):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    app = create_app(TEST_SETTINGS)

    warm_up(app)

    health = app.test_client().get(auth("/health")).get_json()
    assert health["upstream_auth"] is True
    assert LOGIN in health["children"]
    assert librus.calls_to("SynergiaAccounts/fresh") == 0  # no API token is fetched yet


def test_repr_of_the_runtime_and_its_state_holds_no_token_or_password(
    librus, frozen_time
):
    from conftest import fixture_json

    app = create_app(TEST_SETTINGS)
    librus.add_all()
    app.test_client().get(
        auth(f"/{LOGIN}/calendar.ics")
    )  # a cold start fills every token
    rt = app.extensions["school_ical_pl"]
    secrets = {
        fixture_json("portal/token.json")["access_token"],
        fixture_json("portal/token.json")["refresh_token"],
        fixture_json(f"portal/fresh_{LOGIN}.json")["accessToken"],
        TEST_SETTINGS.librus_pass,
        TEST_SETTINGS.access_token,
    }
    assert (
        rt.state.portal_token and rt.state.children[LOGIN].api_token
    )  # they were really stored

    for text in (repr(rt), repr(rt.state), repr(rt.state.children[LOGIN])):
        assert not any(secret in text for secret in secrets)


# --- No import-time side effects ------------------------------------------------------------------

_IMPORT_PROBE = """
import logging, sys, threading
import school_ical_pl.config, school_ical_pl.portal, school_ical_pl.api
import school_ical_pl.feeds, school_ical_pl.web.app
assert logging.getLogger().handlers == [], "logging was configured on import"
assert threading.active_count() == 1, "a thread was started on import"
assert "app" not in sys.modules, "the app.py shim was imported"
"""


def test_importing_the_package_reads_no_env_and_configures_nothing():
    # `-I` ignores PYTHONPATH and the working directory, so pass src/ explicitly; the empty
    # environment has no LIBRUS_* variables: an import that needed them would fail.
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            f"import sys; sys.path.insert(0, {str(ROOT / 'src')!r})\n{_IMPORT_PROBE}",
        ],
        env={},
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr


# --- The app.py shim ------------------------------------------------------------------------------


def _load_shim():
    spec = importlib.util.spec_from_file_location("app_shim", ROOT / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_shim_exposes_a_flask_app_built_from_the_environment(monkeypatch, librus):
    for name, value in MINIMAL_ENV.items():
        monkeypatch.setenv(name, value)

    shim = _load_shim()

    assert isinstance(shim.app, Flask)
    assert shim.app.test_client().get("/health").get_json() == {"status": "ok"}


def test_the_shim_exits_like_before_when_auth_is_required_without_a_token(monkeypatch):
    for name, value in {**MINIMAL_ENV, "ACCESS_TOKEN": ""}.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(SystemExit) as stop:
        _load_shim()

    assert stop.value.code == 1


# --- Deployment -----------------------------------------------------------------------------------


def test_the_image_runs_one_threaded_worker_so_the_cache_is_shared_and_refreshes():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    command = next(
        json.loads(line.removeprefix("CMD "))
        for line in dockerfile.splitlines()
        if line.startswith("CMD ")
    )
    options = dict(itertools.pairwise(command))

    assert options["-w"] == "1"  # the cache is in this one process
    assert options["-k"] == "gthread"
    assert options["--threads"] == "4"


def test_urllib3_is_pinned_to_the_major_version_the_retry_code_needs():
    pins = (ROOT / "requirements.txt").read_text(encoding="utf-8").split()

    assert [p for p in pins if p.startswith("urllib3==2.")]
