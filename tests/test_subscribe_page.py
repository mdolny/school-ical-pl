"""T12: the subscribe page (AC6.1, AC6.2) and its sign-in (AC3.1-3.3).

It takes ACCESS_TOKEN from a Bearer header or from a form that sets a signed cookie. The token is
never logged, and only the feed links of FEED_TOKENS_MODE=shared hold it.
"""

import base64
import dataclasses
import hashlib
import html
import logging
import re
from datetime import timedelta

import pytest
import segno
import time_machine
from conftest import (
    FROZEN_NOW,
    LOGIN,
    LOGIN_2,
    TEST_ACCESS_TOKEN,
    TEST_SETTINGS,
    auth,
)

from school_ical_pl.config import Settings
from school_ical_pl.web.app import create_app

PAGE = "/subscribe"
KINDS = ("calendar", "events", "homework")
BEARER = {"Authorization": f"Bearer {TEST_ACCESS_TOKEN}"}
COOKIE = "subscribe_session"
WRONG = "w" * 32
CHILD = "Ala Testowa"
HTTPS_HOST = "https://feeds.example"
ENV = {
    "LIBRUS_EMAIL": TEST_SETTINGS.librus_email,
    "LIBRUS_PASS": TEST_SETTINGS.librus_pass,
    "ACCESS_TOKEN": TEST_ACCESS_TOKEN,
}
NOTICES = {
    "pl": "Zalecamy FEED_TOKENS_MODE=per-feed",
    "en": "We recommend FEED_TOKENS_MODE=per-feed",
}
HTTP_NOTES = {
    "pl": "Niektóre aplikacje kalendarza wymagają HTTPS",
    "en": "Some calendar apps need HTTPS",
}


def _client(clock, **settings):
    settings = {"feed_tokens_mode": "per-feed"} | settings
    app = create_app(
        dataclasses.replace(TEST_SETTINGS, **settings), clock=clock.monotonic
    )
    return app.test_client()


@pytest.fixture
def page(clock, librus):
    librus.add_all()
    return _client(clock)


def _sign_in(client, token=TEST_ACCESS_TOKEN, path=PAGE, **kwargs):
    return client.post(path, data={"token": token}, **kwargs)


def _links(response, scheme):
    found = re.findall(rf'(?:href|value)="({scheme}://[^"]+)"', response.text)
    return [html.unescape(link) for link in found]


def _assert_private_headers(response):
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    policy = response.headers["Content-Security-Policy"]
    directives = dict(d.split(" ", 1) for d in policy.split("; "))
    assert directives["default-src"] == "'none'"
    assert directives["frame-ancestors"] == "'none'"
    assert directives["form-action"] == "'self'"
    assert directives["base-uri"] == "'none'"
    assert directives["img-src"] == "data:"
    for name in ("script-src", "style-src"):
        assert re.fullmatch(r"'sha256-[A-Za-z0-9+/]{43}='", directives[name])
    return directives


def _assert_sign_in_form(response):
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.content_type == "text/html; charset=utf-8"
    assert re.findall(r"<input[^>]*name=\"(\w+)\"", response.text) == ["token"]
    assert 'type="password"' in response.text
    assert CHILD not in response.text
    assert "/feeds/" not in response.text
    _assert_private_headers(response)


# --- Sign-in ----------------------------------------------------------------------------------


def test_without_a_token_it_shows_the_form_and_asks_librus_nothing(page, librus):
    response = page.get(PAGE)

    _assert_sign_in_form(response)
    assert 'role="alert"' not in response.text
    assert len(librus.mock.calls) == 0


def test_the_admin_token_in_the_url_does_not_open_the_page(page, librus):
    _assert_sign_in_form(page.get(auth(PAGE)))
    assert len(librus.mock.calls) == 0


@pytest.mark.parametrize("given", [WRONG, "", "zażółć", "a=b", "x" * 5000])
def test_a_bad_bearer_token_is_401(page, librus, given):
    header = f"Bearer {given}".encode().decode("latin-1")

    response = page.get(PAGE, headers={"Authorization": header})

    _assert_sign_in_form(response)
    assert 'role="alert"' in response.text
    assert len(librus.mock.calls) == 0


@pytest.mark.parametrize("scheme", ["Bearer", "bearer"])
def test_a_good_bearer_token_opens_the_page(page, scheme):
    response = page.get(
        PAGE, headers={"Authorization": f"{scheme} {TEST_ACCESS_TOKEN}"}
    )

    assert response.status_code == 200
    assert CHILD in response.text
    _assert_private_headers(response)


def test_the_form_sets_a_signed_strict_cookie_that_opens_the_page(page):
    signed_in = _sign_in(page)

    assert signed_in.status_code == 303
    assert signed_in.headers["Location"] == "/subscribe?lang=pl"
    _assert_private_headers(signed_in)
    cookie = signed_in.headers["Set-Cookie"]
    attributes = [part.strip() for part in cookie.split(";")]
    assert attributes[0].startswith(f"{COOKIE}=")
    assert {"HttpOnly", "SameSite=Strict", "Path=/subscribe"} <= set(attributes)
    assert "Secure" not in attributes
    assert TEST_ACCESS_TOKEN not in cookie
    response = page.get(PAGE)
    assert response.status_code == 200
    assert CHILD in response.text


@pytest.mark.parametrize(
    "options",
    [
        {"base_url": "https://feeds.example"},
        {"headers": {"X-Forwarded-Proto": "https"}},
    ],
)
def test_the_cookie_is_secure_over_https(page, options):
    cookie = _sign_in(page, **options).headers["Set-Cookie"]

    assert "Secure" in [part.strip() for part in cookie.split(";")]


@pytest.mark.parametrize("given", [WRONG, "", "zażółć", "\udcff"])
def test_a_wrong_token_in_the_form_is_401_and_sets_no_cookie(page, librus, given):
    body = f"token={given}".encode("utf-8", "surrogatepass")

    response = page.post(
        PAGE, data=body, content_type="application/x-www-form-urlencoded"
    )

    _assert_sign_in_form(response)
    assert 'role="alert"' in response.text
    assert "Set-Cookie" not in response.headers
    assert len(librus.mock.calls) == 0


def test_a_form_without_the_token_field_is_401(page):
    _assert_sign_in_form(page.post(PAGE, data={"other": "1"}))


def test_an_oversized_form_is_refused_with_the_same_headers(page):
    response = _sign_in(page, token="x" * 10_000)

    assert response.status_code == 413
    assert "Set-Cookie" not in response.headers
    _assert_private_headers(response)


def _cookie_status(client, value):
    client.set_cookie(COOKIE, value, path=PAGE)
    return client.get(PAGE).status_code


def test_a_forged_or_damaged_cookie_is_401(page):
    _sign_in(page)
    good = page.get_cookie(COOKIE, path=PAGE).value
    expires, signature = good.split(".")

    forged = [
        "",
        "garbage",
        TEST_ACCESS_TOKEN,
        f"{int(expires) + 1}.{signature}",
        f"{expires}.{'0' * 64}",
        f"².{signature}",
        f"{good}x",
    ]

    assert [_cookie_status(page, value) for value in forged] == [401] * len(forged)
    assert _cookie_status(page, good) == 200


def test_the_cookie_expires(page, clock):
    with time_machine.travel(FROZEN_NOW, tick=False) as now:
        _sign_in(page)
        value = page.get_cookie(COOKIE, path=PAGE).value
        now.shift(timedelta(hours=11, minutes=59))
        assert page.get(PAGE).status_code == 200
        now.shift(timedelta(minutes=2))
        assert _cookie_status(page, value) == 401


def test_changing_the_access_token_ends_the_session(page, clock):
    _sign_in(page)
    value = page.get_cookie(COOKIE, path=PAGE).value

    assert _cookie_status(_client(clock, access_token=WRONG), value) == 401


def test_a_wrong_bearer_token_is_not_rescued_by_a_good_cookie(page):
    _sign_in(page)

    response = page.get(PAGE, headers={"Authorization": f"Bearer {WRONG}"})

    assert response.status_code == 401


def test_another_authorization_scheme_leaves_the_cookie_in_charge(page):
    """A reverse proxy with its own Basic auth sends that header along."""
    _sign_in(page)

    response = page.get(PAGE, headers={"Authorization": "Basic cGFyZW50Ong="})

    assert response.status_code == 200


def test_other_routes_do_not_take_the_cookie_or_the_bearer_token(page):
    _sign_in(page)

    assert page.get("/", headers=BEARER).status_code == 401
    assert page.get("/subscribe/", headers=BEARER).status_code == 401


# --- What the page holds ----------------------------------------------------------------------


@pytest.mark.usefixtures("frozen_time")
def test_it_lists_every_child_and_feed_with_links_that_work(page):
    index = page.get(auth("/")).get_json()["calendars"]

    response = page.get(PAGE, base_url="https://localhost", headers=BEARER)

    paths = [
        index[login][f"{name}_url"]
        for login in (LOGIN, LOGIN_2)
        for name in ("timetable", "events", "homework")
    ]
    assert _links(response, "https") == [f"https://localhost{path}" for path in paths]
    assert _links(response, "webcal") == [f"webcal://localhost{path}" for path in paths]
    assert CHILD in response.text
    assert page.get(paths[0]).status_code == 200


def test_every_feed_has_an_inline_qr_code_of_its_webcal_link(page):
    response = page.get(PAGE, headers=BEARER)

    expected = [
        segno.make(link, error="m").svg_inline(
            dark="#000", light="#fff", omitsize=True, border=4
        )
        for link in _links(response, "webcal")
    ]
    assert re.findall(r"<svg.*?</svg>", response.text, re.DOTALL) == expected
    assert len(expected) == 2 * len(KINDS)


def test_links_follow_the_host_and_the_path_prefix_the_page_was_opened_with(page):
    response = page.get(
        PAGE,
        base_url="http://szkola.example:8443/ical",
        headers=BEARER,
    )

    links = _links(response, "http")
    assert links
    assert all(
        link.startswith("http://szkola.example:8443/ical/feeds/") for link in links
    )


def test_the_page_never_holds_the_admin_token_or_a_login_form(page):
    response = page.get(PAGE, headers=BEARER)

    assert TEST_ACCESS_TOKEN not in response.text
    assert base64.b64encode(TEST_ACCESS_TOKEN.encode()).decode() not in response.text
    assert "<form" not in response.text
    assert "password" not in response.text


def test_the_policy_allows_exactly_the_inline_style_and_script(page):
    response = page.get(PAGE, headers=BEARER)
    directives = _assert_private_headers(response)

    for tag, name in (("style", "style-src"), ("script", "script-src")):
        (source,) = re.findall(rf"<{tag}>(.*?)</{tag}>", response.text, re.DOTALL)
        digest = base64.b64encode(hashlib.sha256(source.encode()).digest()).decode()
        assert directives[name] == f"'sha256-{digest}'"
    assert not re.search(r"<[^>]+\s(style|on[a-z]+)=", response.text)
    assert "console." not in response.text


def test_a_child_name_is_escaped(page, librus):
    page.get(PAGE, headers=BEARER)
    rt = page.application.extensions["school_ical_pl"]
    rt.state.children[LOGIN].name = '<img src=x onerror="a()">'

    response = page.get(PAGE, headers=BEARER)

    assert "<img" not in response.text
    assert "&lt;img src=x" in response.text


def test_it_is_polish_by_default_and_english_on_request(page):
    polish = page.get(PAGE, headers=BEARER)
    english = page.get(f"{PAGE}?lang=en", headers=BEARER)

    assert '<html lang="pl">' in polish.text
    assert "Plan lekcji" in polish.text and "Kopiuj link" in polish.text
    assert '<html lang="en">' in english.text
    assert "Lessons" in english.text and "Copy link" in english.text
    assert "Plan lekcji" not in english.text
    assert _links(polish, "http") == _links(english, "http")
    assert _links(polish, "http")


def test_feed_lang_sets_the_default_language(clock, librus):
    librus.add_all()

    response = _client(clock, feed_lang="en").get(PAGE)

    assert '<html lang="en">' in response.text


@pytest.mark.parametrize("query", ["lang=de", "lang=", "lang=%FF", "lang=\xff"])
def test_an_unknown_language_falls_back_to_the_default(page, query):
    response = page.get(PAGE, environ_overrides={"QUERY_STRING": query})

    assert response.status_code == 401
    assert '<html lang="pl">' in response.text


def test_the_sign_in_form_keeps_the_language(page):
    form = page.get(f"{PAGE}?lang=en")

    assert 'action="/subscribe?lang=en"' in form.text
    signed_in = _sign_in(page, path=f"{PAGE}?lang=en")
    assert signed_in.headers["Location"] == "/subscribe?lang=en"


@pytest.mark.parametrize("lang", ["pl", "en"])
def test_it_explains_the_filters(page, lang):
    response = page.get(f"{PAGE}?lang={lang}", headers=BEARER)

    for example in (
        "types=exam,quiz",
        "subjects=Matematyka,Fizyka",
        "cancelled=strike",
        "reminder=1d@18:00",
        "lang=en",
    ):
        assert f"<code>{example}</code>" in response.text


@pytest.mark.usefixtures("frozen_time")
def test_the_filter_examples_work_on_the_links(page):
    link = _links(page.get(PAGE, headers=BEARER), "http")[1]

    response = page.get(
        link.removeprefix("http://localhost")
        + "&types=exam,quiz&subjects=Matematyka,Fizyka&reminder=1d@18:00&lang=en"
    )

    assert response.status_code == 200


# --- Other states -----------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["pl", "en"])
def test_in_shared_mode_it_shows_the_links_and_recommends_per_feed(clock, librus, lang):
    librus.add_all()
    client = _client(clock, feed_tokens_mode="shared")
    index = client.get(auth("/")).get_json()["calendars"]

    response = client.get(
        f"{PAGE}?lang={lang}", base_url="https://localhost", headers=BEARER
    )

    assert response.status_code == 200
    links = _links(response, "https")
    assert links[:3] == [
        f"https://localhost{index[LOGIN][f'{name}_url']}"
        for name in ("timetable", "events", "homework")
    ]
    assert all(link.endswith(f"token={TEST_ACCESS_TOKEN}") for link in links)
    assert len(_links(response, "webcal")) == response.text.count("<svg") == 6
    assert NOTICES[lang] in response.text
    _assert_private_headers(response)


def test_in_shared_mode_the_form_opens_the_same_links(clock, librus):
    librus.add_all()
    client = _client(clock, feed_tokens_mode="shared")

    _assert_sign_in_form(client.get(PAGE))
    _sign_in(client)

    assert len(_links(client.get(PAGE), "http")) == 6


def test_per_feed_mode_has_no_shared_mode_notice(page):
    response = page.get(PAGE, headers=BEARER)

    assert "FEED_TOKENS_MODE" not in response.text


# --- http, https and PUBLIC_URL ---------------------------------------------------------------


@pytest.mark.parametrize("lang", ["pl", "en"])
def test_over_http_the_links_say_http_and_it_warns(page, lang):
    response = page.get(f"{PAGE}?lang={lang}", headers=BEARER)

    links = _links(response, "http")
    assert links and links[0].startswith("http://localhost/feeds/")
    assert _links(response, "webcal") == [
        link.replace("http://", "webcal://", 1) for link in links
    ]
    assert "https://" not in response.text
    assert "Link HTTPS" not in response.text and "HTTPS link" not in response.text
    assert ("Link HTTP<" if lang == "pl" else "HTTP link<") in response.text
    assert HTTP_NOTES[lang] in response.text


def test_over_https_there_is_no_http_warning(page):
    response = page.get(PAGE, base_url="https://localhost", headers=BEARER)

    assert _links(response, "https") and not _links(response, "http")
    assert "Link HTTPS<" in response.text
    assert HTTP_NOTES["pl"] not in response.text


def test_a_forwarded_header_from_another_host_does_not_change_the_links(page):
    response = page.get(
        PAGE,
        headers=BEARER
        | {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.test"},
    )

    assert _links(response, "http")[0].startswith("http://localhost/feeds/")
    assert "evil.test" not in response.text


@pytest.mark.parametrize(
    "public_url",
    [HTTPS_HOST, f"{HTTPS_HOST}:8443/ical", "http://192.0.2.7:8082"],
)
def test_public_url_is_where_the_links_point(clock, librus, public_url):
    librus.add_all()
    client = _client(clock, public_url=public_url)

    response = client.get(PAGE, base_url="http://inside:8080/proxy", headers=BEARER)

    scheme, rest = public_url.split("://")
    links = _links(response, scheme)
    assert links and all(link.startswith(f"{public_url}/feeds/") for link in links)
    assert all(
        link.startswith(f"webcal://{rest}/feeds/")
        for link in _links(response, "webcal")
    )
    assert "inside:8080" not in response.text
    assert (HTTP_NOTES["pl"] in response.text) == (scheme == "http")


# --- Behind a proxy that strips PUBLIC_URL's path -------------------------------------------------


@pytest.mark.parametrize(
    ("public_url", "page_path"),
    [(f"{HTTPS_HOST}/cal", "/cal/subscribe"), (HTTPS_HOST, "/subscribe")],
)
def test_sign_in_stays_under_the_path_of_public_url(
    clock, librus, public_url, page_path
):
    librus.add_all()
    app = _client(clock, public_url=public_url).application
    # The proxy hands over /subscribe, so the cookie is passed on by hand.
    proxied = app.test_client(use_cookies=False)

    form = proxied.get(PAGE)

    assert f'action="{page_path}?lang=pl"' in form.text
    assert f'href="{page_path}?lang=en"' in form.text
    signed_in = _sign_in(proxied)
    assert signed_in.status_code == 303
    assert signed_in.headers["Location"] == f"{page_path}?lang=pl"
    cookie, *attributes = signed_in.headers["Set-Cookie"].split("; ")
    assert f"Path={page_path}" in attributes
    assert proxied.get(PAGE, headers={"Cookie": cookie}).status_code == 200


def test_the_retry_link_stays_under_the_path_of_public_url(clock, librus):
    librus.add_portal_login(login_status=200)
    client = _client(clock, public_url=f"{HTTPS_HOST}/cal")

    response = client.get(PAGE, headers=BEARER)

    assert response.status_code == 503
    assert 'href="/cal/subscribe?lang=pl">Spróbuj ponownie' in response.text


@pytest.mark.parametrize(
    ("public_url", "secure"),
    [(HTTPS_HOST, True), ("http://192.0.2.7:8082", False)],
)
def test_the_cookie_is_as_secure_as_the_links(clock, librus, public_url, secure):
    cookie = _sign_in(_client(clock, public_url=public_url)).headers["Set-Cookie"]

    assert ("Secure" in cookie.split("; ")) is secure


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("", ""),
        (f" {HTTPS_HOST}/ ", HTTPS_HOST),
        ("http://[::1]:8082/ical/", "http://[::1]:8082/ical"),
    ],
)
def test_public_url_is_read_from_the_environment(given, expected):
    assert Settings.from_env({**ENV, "PUBLIC_URL": given}).public_url == expected


@pytest.mark.parametrize(
    "given",
    [
        "feeds.example",
        "ftp://feeds.example",
        "webcal://feeds.example",
        "https://",
        "https://user:secret@feeds.example",
        "https://feeds.example?token=abc",
        "https://feeds.example/#top",
        "https://feeds.example/a b",
        'https://feeds.example/"><script>',
        "https://feeds.example//evil.test",
    ],
)
def test_a_public_url_that_cannot_be_used_stops_the_start(caplog, given):
    with pytest.raises(SystemExit):
        Settings.from_env({**ENV, "PUBLIC_URL": given})

    assert "PUBLIC_URL must be" in caplog.text
    assert "secret" not in caplog.text
    with pytest.raises(ValueError, match="PUBLIC_URL"):
        create_app(dataclasses.replace(TEST_SETTINGS, public_url=given))


def test_without_auth_it_opens_and_links_carry_no_token(clock, librus):
    librus.add_all()
    client = _client(clock, access_token="", require_auth=False)

    response = client.get(PAGE)

    assert response.status_code == 200
    assert all(link.endswith(".ics") for link in _links(response, "http"))
    assert _links(response, "http")
    assert "<code>?</code>" in response.text
    signed_in = _sign_in(client, token="")
    assert signed_in.status_code == 303
    assert "Set-Cookie" not in signed_in.headers


def test_when_librus_is_down_it_says_so(clock, librus):
    librus.add_portal_login(login_status=200)

    response = _client(clock).get(PAGE, headers=BEARER)

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "300"
    assert "Librus jest teraz niedostępny" in response.text
    assert "/feeds/" not in response.text
    _assert_private_headers(response)


def test_an_account_without_children_says_so(page):
    page.get(PAGE, headers=BEARER)
    page.application.extensions["school_ical_pl"].state.children.clear()

    response = page.get(PAGE, headers=BEARER)

    assert response.status_code == 200
    assert "Na tym koncie nie ma dzieci." in response.text


@pytest.mark.parametrize("mode", ["per-feed", "shared"])
def test_nothing_private_is_logged(clock, librus, caplog, mode):
    librus.add_all()
    page = _client(clock, feed_tokens_mode=mode)
    caplog.set_level(logging.DEBUG)

    page.get(PAGE)
    page.get(PAGE, headers={"Authorization": f"Bearer {WRONG}"})
    _sign_in(page, token=WRONG)
    _sign_in(page)
    response = page.get(PAGE)

    text = "\n".join(
        caplog.handler.format(r) for r in caplog.records if r.levelno >= logging.INFO
    )
    link_tokens = [link.split("token=")[1] for link in _links(response, "http")]
    assert link_tokens
    for private in (TEST_ACCESS_TOKEN, WRONG, CHILD, LOGIN, "token=", *link_tokens):
        assert private not in text, private
