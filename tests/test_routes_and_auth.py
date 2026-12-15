"""Routes, access token and the portal login, as they behave today."""

from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import (
    LOGIN,
    LOGIN_2,
    PORTAL,
    TEST_ACCESS_TOKEN,
    auth,
    fixture_text,
    load_app_copy,
)

# --- Access token ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", ["/", f"/{LOGIN}/calendar.ics", f"/{LOGIN}/events.ics"]
)
@pytest.mark.parametrize(
    "query", ["", "?token=", "?token=wrong", "?Token=" + TEST_ACCESS_TOKEN]
)
def test_everything_but_health_needs_the_access_token(client, librus, path, query):
    librus.add_all()

    assert client.get(path + query).status_code == 401
    assert len(librus.mock.calls) == 0  # refused before any upstream call


def test_health_is_open_and_minimal_without_a_token(client, librus):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_health_with_a_wrong_token_stays_minimal(client, librus):
    assert client.get("/health?token=wrong").get_json() == {"status": "ok"}


def test_health_with_the_token_reports_upstream_and_cache_state(
    client, librus, frozen_time, clock
):
    librus.add_all()
    before = client.get(auth("/health")).get_json()
    client.get(auth(f"/{LOGIN}/calendar.ics"))
    after = client.get(auth("/health")).get_json()

    assert before == {"status": "ok", "upstream_auth": False, "children": {}}
    assert after == {
        "status": "ok",
        "upstream_auth": True,
        "children": {
            LOGIN: {
                "name": "Ala Testowa",
                "timetable_cached": True,
                "events_cached": False,
            },
            LOGIN_2: {
                "name": "Bartek Przykładowy",
                "timetable_cached": False,
                "events_cached": False,
            },
        },
    }


def test_index_lists_every_child_with_feed_urls_that_carry_the_token(
    client, librus, frozen_time, clock
):
    librus.add_all()

    response = client.get(auth("/"))

    assert response.status_code == 200
    assert response.get_json() == {
        "calendars": {
            LOGIN: {
                "name": "Ala Testowa",
                "timetable_url": f"/{LOGIN}/calendar.ics?token={TEST_ACCESS_TOKEN}",
                "events_url": f"/{LOGIN}/events.ics?token={TEST_ACCESS_TOKEN}",
            },
            LOGIN_2: {
                "name": "Bartek Przykładowy",
                "timetable_url": f"/{LOGIN_2}/calendar.ics?token={TEST_ACCESS_TOKEN}",
                "events_url": f"/{LOGIN_2}/events.ics?token={TEST_ACCESS_TOKEN}",
            },
        }
    }


@pytest.mark.parametrize("feed", ["calendar.ics", "events.ics"])
def test_unknown_login_is_a_404(client, librus, frozen_time, clock, feed):
    librus.add_all()

    response = client.get(auth(f"/9999999/{feed}"))

    assert (response.status_code, response.get_data(as_text=True)) == (404, "Not found")


def test_unknown_path_is_a_404(client, librus):
    assert client.get(auth("/nothing/here/at/all")).status_code == 404


def test_without_a_configured_token_and_with_auth_not_required_every_route_is_open(
    monkeypatch, librus, frozen_time
):
    from conftest import FakeClock

    module = load_app_copy(
        monkeypatch,
        FakeClock(),
        REQUIRE_AUTH="false",
        LIBRUS_EMAIL="parent@example.invalid",
        LIBRUS_PASS="x",
    )
    librus.add_all()

    response = module.app.test_client().get("/")

    assert response.status_code == 200
    assert (
        response.get_json()["calendars"][LOGIN]["timetable_url"]
        == f"/{LOGIN}/calendar.ics"
    )  # no token suffix


@pytest.mark.parametrize("required", ["true", "1", "yes", "TRUE"])
def test_startup_refuses_to_run_without_a_token_when_auth_is_required(
    monkeypatch, required
):
    from conftest import FakeClock

    with pytest.raises(SystemExit) as stop:
        load_app_copy(
            monkeypatch,
            FakeClock(),
            REQUIRE_AUTH=required,
            LIBRUS_EMAIL="parent@example.invalid",
            LIBRUS_PASS="x",
        )

    assert stop.value.code == 1


def test_startup_needs_the_librus_credentials(monkeypatch):
    from conftest import FakeClock

    monkeypatch.delenv("LIBRUS_EMAIL", raising=False)
    with pytest.raises(KeyError):
        load_app_copy(monkeypatch, FakeClock(), ACCESS_TOKEN="t", LIBRUS_PASS="x")


# --- Portal login ---------------------------------------------------------------------------------


def _cold_start(client, librus):
    librus.add_all()
    return client.get(auth(f"/{LOGIN}/calendar.ics"))


def test_cold_start_calls_upstream_in_this_order(client, librus, frozen_time, clock):
    assert _cold_start(client, librus).status_code == 200

    sequence = [
        f"{c.request.method} {urlsplit(c.request.url).path}{'?' + urlsplit(c.request.url).query if urlsplit(c.request.url).query else ''}"
        for c in librus.mock.calls
    ]
    assert sequence == [
        "GET /konto-librus/redirect/dru",
        "POST /konto-librus/login/action",
        "GET /konto-librus/hop/1",
        "POST /oauth2/access_token",
        "GET /api/v3/SynergiaAccounts",
        f"GET /api/v3/SynergiaAccounts/fresh/{LOGIN}",
        "GET /2.0/Timetables?weekStart=2026-03-02",
        "GET /2.0/Timetables?weekStart=2026-03-09",
        "GET /2.0/Timetables?weekStart=2026-03-16",
        "GET /2.0/Timetables?weekStart=2026-03-23",
    ]


def test_login_posts_the_credentials_hidden_fields_and_csrf_header(
    client, librus, frozen_time, clock
):
    _cold_start(client, librus)

    login = next(
        c.request
        for c in librus.mock.calls
        if c.request.method == "POST" and "login/action" in c.request.url
    )
    form = parse_qs(login.body)
    assert sorted(parse_qs(login.body, keep_blank_values=True)) == [
        "email",
        "empty_field",
        "nonce",
        "password",
        "state",
    ]
    assert form["email"] == ["parent@example.invalid"] and form["password"] == [
        "test-password"
    ]
    assert form["state"] == ["synthetic-state"] and form["nonce"] == ["synthetic-nonce"]
    assert login.headers["X-CSRF-TOKEN"] == "synthetic-csrf-token"
    assert login.headers["Referer"] == f"{PORTAL}/konto-librus/redirect/dru"
    assert (
        login.headers["User-Agent"]
        == "Mozilla/5.0 (Linux; Android 12; Build/RQ3A) LibrusMobileApp"
    )
    assert login.headers["X-Requested-With"] == "pl.librus.librustv2"


def test_the_code_is_exchanged_for_tokens_that_later_calls_use(
    client, librus, frozen_time, clock
):
    _cold_start(client, librus)

    token_request = next(
        c.request for c in librus.mock.calls if "oauth2/access_token" in c.request.url
    )
    assert parse_qs(token_request.body) == {
        "client_id": ["VaItV6oRutdo8fnjJwysnTjVlvaswf52ZqmXsJGP"],
        "grant_type": ["authorization_code"],
        "code": ["synthetic-code"],
        "redirect_uri": ["app://librus"],
    }
    accounts = next(
        c.request
        for c in librus.mock.calls
        if c.request.url.endswith("/api/v3/SynergiaAccounts")
    )
    assert accounts.headers["Authorization"] == "Bearer fake-portal-access-1"
    timetable = next(
        c.request for c in librus.mock.calls if "/2.0/Timetables" in c.request.url
    )
    assert timetable.headers["Authorization"] == "Bearer fake-api-token-ala"


def test_login_works_without_a_csrf_meta_tag_and_sends_no_csrf_header(
    client, librus, frozen_time, clock
):
    html = fixture_text("portal/authorize.html").replace(
        '<meta name="csrf-token" content="synthetic-csrf-token">', ""
    )
    librus.add_portal_login(authorize_html=html)
    librus.add_portal_token()
    librus.add_accounts()

    assert client.get(auth("/")).status_code == 200
    login = next(
        c.request
        for c in librus.mock.calls
        if c.request.method == "POST" and "login/action" in c.request.url
    )
    assert "X-CSRF-TOKEN" not in login.headers


def test_login_follows_several_http_redirects_before_the_app_redirect(
    client, librus, frozen_time, clock
):
    librus.add_portal_login(hops=3)
    librus.add_portal_token()
    librus.add_accounts()

    assert client.get(auth("/")).status_code == 200
    assert librus.calls_to("/konto-librus/hop/") == 3


@pytest.mark.parametrize(
    "login_kwargs",
    [
        {"code": None},  # redirect chain ends without app://librus?code=
        {
            "login_status": 200
        },  # bad credentials: Librus answers 200 with the login form again
    ],
    ids=["no-code-in-chain", "no-redirect-at-all"],
)
def test_a_failed_portal_login_is_a_503_and_nothing_else_is_called(
    client, librus, frozen_time, clock, login_kwargs
):
    librus.add_portal_login(**login_kwargs)
    librus.add_portal_token()
    librus.add_accounts()

    response = client.get(auth("/"))

    assert response.status_code == 503
    assert response.get_json() == {"error": "Service temporarily unavailable"}
    assert librus.calls_to("oauth2/access_token") == 0
    assert librus.calls_to("SynergiaAccounts") == 0


def test_a_failing_token_exchange_is_a_503_on_the_feed_routes(
    client, librus, frozen_time, clock
):
    librus.add_portal_login()
    librus.add_portal_token(status=500)

    for feed in ("calendar.ics", "events.ics"):
        response = client.get(auth(f"/{LOGIN}/{feed}"))
        assert (response.status_code, response.get_data(as_text=True)) == (
            503,
            "Service temporarily unavailable",
        )


def test_a_failing_account_list_is_a_503_and_is_retried_on_the_next_request(
    client, librus, frozen_time, clock
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.mock.get(f"{PORTAL}/api/v3/SynergiaAccounts", status=500)

    assert client.get(auth("/")).status_code == 503
    assert client.get(auth("/")).status_code == 503
    # The portal token is kept, so the second request does not log in again; it only asks again.
    assert librus.calls_to("login/action") == 1
    assert librus.calls_to("SynergiaAccounts") == 2


def test_a_portal_401_triggers_one_token_refresh_and_a_retry(
    client, librus, frozen_time, clock
):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.mock.get(f"{PORTAL}/api/v3/SynergiaAccounts", status=401)
    librus.add_portal_refresh()
    librus.add_accounts()

    response = client.get(auth("/"))

    assert response.status_code == 200
    refresh = next(
        c.request
        for c in librus.mock.calls
        if b"refresh_token" in (c.request.body or "").encode()
    )
    assert parse_qs(refresh.body)["refresh_token"] == ["fake-portal-refresh-1"]
    retry = [
        c.request
        for c in librus.mock.calls
        if c.request.url.endswith("/api/v3/SynergiaAccounts")
    ][-1]
    assert retry.headers["Authorization"] == "Bearer fake-portal-access-2"


def test_a_failing_token_refresh_is_a_503(client, librus, frozen_time, clock):
    librus.add_portal_login()
    librus.add_portal_token()
    librus.mock.get(f"{PORTAL}/api/v3/SynergiaAccounts", status=401)
    librus.add_portal_refresh(status=400)

    assert client.get(auth("/")).status_code == 503
