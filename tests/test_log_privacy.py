"""T7, AC3.2 and security L2: no tokens, query strings, logins or child names at INFO and above.

Also the PORTAL_CHANGED tag (architecture 3.2).
"""

import copy
import logging

import pytest
from conftest import API, LOGIN, LOGIN_2, PORTAL, TEST_ACCESS_TOKEN, auth

from school_ical_pl.config import configure_logging
from school_ical_pl.errors import PortalChanged

PRIVATE = (
    "Ala Testowa",
    "Testowa",
    "Bartek",
    LOGIN,
    LOGIN_2,
    TEST_ACCESS_TOKEN,
    "token=",
)


def _at_info_and_above(caplog):
    return "\n".join(
        caplog.handler.format(r) for r in caplog.records if r.levelno >= logging.INFO
    )


def test_a_day_with_failures_logs_no_private_data_above_debug(
    client, librus, frozen_time, clock, caplog
):
    caplog.set_level(logging.DEBUG)
    librus.add_portal_login()
    librus.add_portal_token()
    librus.add_accounts()
    librus.add_fresh_token()
    librus.add_api("Subjects", status=404)
    librus.add_api("Users", status=500)
    librus.add_api("HomeWorks/Categories", "api/hw_categories.json")
    librus.add_api("HomeWorks", "api/homeworks.json")
    librus.add_api("ParentTeacherConferences", status=404)
    librus.add_api("SchoolFreeDays", "api/free_days.json")
    librus.add_timetable()

    urls = [auth("/"), auth("/health")]
    urls += [auth(f"/{LOGIN}/{kind}.ics") for kind in ("calendar", "events")]
    assert [client.get(url).status_code for url in urls] == [200] * 4
    librus.mock.replace("GET", f"{API}/HomeWorks", status=500)
    clock.advance(1860)
    assert client.get(auth(f"/{LOGIN}/events.ics")).status_code == 200
    clock.advance(8 * 24 * 3600)
    assert client.get(auth(f"/{LOGIN}/events.ics")).status_code == 503

    text = _at_info_and_above(caplog)
    assert "child " in text and "is not available" in text
    for private in PRIVATE:
        assert private not in text, private
    debug = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG]
    assert any("Ala Testowa" in message for message in debug)


def test_the_dev_servers_request_lines_are_not_logged():
    configure_logging()

    assert not logging.getLogger("werkzeug").isEnabledFor(logging.INFO)


@pytest.mark.parametrize(
    ("setup", "step"),
    [
        pytest.param(
            lambda librus: librus.add_portal_login(
                authorize_html="<html>private-body</html>"
            ),
            "portal login page: the CSRF token is missing",
            id="no-csrf",
        ),
        pytest.param(
            lambda librus: (
                librus.add_portal_login(),
                librus.add_portal_token(),
                librus.mock.get(
                    f"{PORTAL}/api/v3/SynergiaAccounts",
                    json={"accounts": [{"private-body": 1}]},
                ),
            ),
            "account list: expected keys are missing",
            id="account-keys",
        ),
    ],
)
def test_a_changed_portal_is_tagged_with_the_step_and_without_the_body(
    client, librus, frozen_time, caplog, setup, step
):
    setup(librus)

    assert client.get(auth(f"/{LOGIN}/calendar.ics")).status_code == 503

    assert f"PORTAL_CHANGED {step}" in caplog.text
    assert "private-body" not in caplog.text


def test_the_tag_is_not_doubled_on_a_copy_of_the_error():
    error = PortalChanged("step")

    assert str(copy.copy(error)) == str(error) == "PORTAL_CHANGED step"
