"""T18: the link builder of the subscribe page (AC6.3). A plain GET form, no JavaScript."""

import html
import logging
import re
from urllib.parse import quote

import pytest
import responses
import segno
from conftest import API, LOGIN, LOGIN_2, TEST_ACCESS_TOKEN, TEST_SETTINGS
from test_subscribe_page import (
    BEARER,
    HTTPS_HOST,
    PAGE,
    _assert_private_headers,
    _client,
)

from school_ical_pl.filters import CANCELLED_MODES, TYPES
from school_ical_pl.i18n import LANGUAGES, page_labels
from school_ical_pl.links import feed_id, feed_path, feed_token
from school_ical_pl.web.builder import TYPE_ORDER

ORIGIN = "http://localhost"
OPTIONS = {
    "calendar": {"subject", "cancelled", "calendar_lang"},
    "events": {"types", "subject", "remind", "at", "calendar_lang"},
    "homework": {"subject", "remind", "at", "calendar_lang"},
}
PL_AT_POLSKI = "J%C4%99zyk%20polski"
ALL_TYPES = ["exam", "quiz", "other", "meeting", "freeday"]


@pytest.fixture
def page(clock, librus):
    librus.add_all()
    return _client(clock)


def _settings(client):
    return client.application.extensions["school_ical_pl"].settings


def _fid(login=LOGIN, settings=TEST_SETTINGS):
    return feed_id(settings, login)


def _open(client, kind="calendar", *, login=LOGIN, lang="pl", make=False, **fields):
    """The page as the browser asks for it after a form was sent."""
    child = _fid(login, _settings(client))
    query = {"lang": lang, "child": child, "feed": kind, **fields}
    if make:
        query["make"] = "1"
    return client.get(PAGE, query_string=query, headers=BEARER)


def _forms(response):
    return re.findall(r"<form[^>]*>.*?</form>", response.text, re.DOTALL)


def _fields(form):
    return set(re.findall(r'<(?:input|select)[^>]*? name="([^"]+)"', form))


def _built(response):
    """The link the builder made, or None."""
    found = re.search(r'id="url-built"[^>]*? value="([^"]+)"', response.text)
    return html.unescape(found[1]) if found else None


def _subjects(response):
    found = re.findall(r'name="subject" value="([^"]*)"', response.text)
    return [html.unescape(name) for name in found]


def _plain(client, kind, login=LOGIN):
    """The feed link without filters, as the page lists it."""
    settings = _settings(client)
    return f"{ORIGIN}{feed_path(settings, _fid(login, settings), kind)}"


def test_first_it_asks_for_the_child_and_the_feed_only(page):
    response = page.get(PAGE, headers=BEARER)

    (form,) = _forms(response)
    assert 'method="get"' in form
    assert f'action="{PAGE}#builder"' in form
    assert _fields(form) == {"lang", "child", "feed"}
    assert re.findall(r'<option value="([^"]+)"', form) == [_fid(LOGIN), _fid(LOGIN_2)]
    assert re.findall(r'name="feed" value="([^"]+)"', form) == list(OPTIONS)
    assert LOGIN not in response.text
    assert _built(response) is None


@pytest.mark.parametrize("kind", OPTIONS)
def test_it_offers_only_the_options_of_that_feed(page, kind):
    response = _open(page, kind)

    assert response.status_code == 200
    _, options = _forms(response)
    assert 'method="get"' in options
    assert f'action="{PAGE}#result"' in options
    assert _fields(options) == OPTIONS[kind] | {"lang", "child", "feed"}
    assert _built(response) is None
    assert TEST_ACCESS_TOKEN not in response.text


def test_events_offer_the_five_types_and_reminders_up_to_seven_days(page):
    response = _open(page, "events")

    assert re.findall(r'name="types" value="([^"]+)"', response.text) == ALL_TYPES
    (select,) = re.findall(
        r'<select[^>]*name="remind".*?</select>', response.text, re.DOTALL
    )
    assert re.findall(r'<option value="([^"]*)"', select) == ["", *"01234567"]
    assert re.search(r'name="at" type="time" value="18:00"', response.text)


def test_subjects_are_the_names_librus_has(page):
    assert _subjects(_open(page)) == ["Biologia", "Język polski", "Matematyka"]


def test_names_a_link_cannot_carry_are_left_out(clock, librus):
    librus.add_all()
    librus.mock.remove(responses.GET, f"{API}/Subjects")
    names = ["Fizyka", "fizyka ", "Plastyka, muzyka", "x" * 65, "  ", "Chemia"]
    subjects = [{"Id": i, "Name": name} for i, name in enumerate(names)]
    librus.add_api("Subjects", json={"Subjects": subjects})

    assert _subjects(_open(_client(clock))) == ["Chemia", "Fizyka"]


def test_the_form_has_exactly_the_values_the_filters_take():
    assert sorted(TYPE_ORDER) == sorted(TYPES)
    for lang in LANGUAGES:
        labels = page_labels(lang)
        assert set(labels.type_names) == TYPES
        assert set(labels.cancelled_names) == set(CANCELLED_MODES)


HOSTILE = """<script>"&'</script>"""


@pytest.mark.usefixtures("frozen_time")
@pytest.mark.parametrize("kind", OPTIONS)
def test_a_hostile_subject_name_is_escaped_and_its_link_works(clock, librus, kind):
    librus.add_all()
    librus.mock.remove(responses.GET, f"{API}/Subjects")
    subjects = [{"Id": 101, "Name": HOSTILE}, {"Id": 102, "Name": "Język polski"}]
    librus.add_api("Subjects", json={"Subjects": subjects})
    client = _client(clock)

    response = _open(client, kind, subject=HOSTILE, make=True)

    assert response.status_code == 200
    assert HOSTILE in _subjects(response)
    assert '<script>"' not in response.text
    assert response.text.count("<script>") == 1  # the page's own
    link = _built(response)
    assert link == _plain(client, kind) + f"&subjects={quote(HOSTILE, safe='')}"
    feed = client.get(link.removeprefix(ORIGIN))
    assert feed.status_code == 200
    if kind == "events":
        text = feed.data.replace(b"\r\n ", b"").decode()
        assert "Ułamki zwykłe" in text  # subject 101
        assert "Lektura" not in text  # subject 102


@pytest.mark.parametrize("kind", OPTIONS)
def test_without_subject_names_the_page_works_and_says_so(clock, librus, kind):
    librus.add_all()
    librus.mock.remove(responses.GET, f"{API}/Subjects")
    librus.add_api("Subjects", status=500)
    client = _client(clock)

    response = _open(client, kind, make=True)

    assert response.status_code == 200
    assert _subjects(response) == []
    assert "Lista przedmiotów jest teraz niedostępna" in response.text
    assert _built(response) == _plain(client, kind)


def test_a_ticked_subject_stays_when_the_names_cannot_be_loaded(clock, librus):
    librus.add_all()
    librus.mock.remove(responses.GET, f"{API}/Subjects")
    librus.add_api("Subjects", status=500)
    client = _client(clock)

    response = _open(client, subject="Matematyka", make=True)

    assert _subjects(response) == ["Matematyka"]
    assert _built(response) == _plain(client, "calendar") + "&subjects=Matematyka"


# (feed, what the form sends, what one would type by hand, whether the feed changes)
CHOICES = [
    ("calendar", {}, "", False),
    ("calendar", {"cancelled": "hide"}, "", False),
    ("calendar", {"cancelled": "show"}, "&cancelled=show", True),
    ("calendar", {"cancelled": "strike"}, "&cancelled=strike", True),
    ("calendar", {"subject": "Matematyka"}, "&subjects=Matematyka", True),
    (
        "calendar",
        {"subject": ["Matematyka", "Język polski"]},
        f"&subjects=Matematyka,{PL_AT_POLSKI}",
        True,
    ),
    ("calendar", {"calendar_lang": "pl"}, "", False),
    ("calendar", {"calendar_lang": "en"}, "&lang=en", True),
    ("events", {}, "", False),
    *(("events", {"types": kind}, f"&types={kind}", True) for kind in ALL_TYPES),
    ("events", {"types": ["exam", "quiz"]}, "&types=exam,quiz", True),
    ("events", {"subject": "Matematyka"}, "&subjects=Matematyka", True),
    ("events", {"remind": "", "at": "18:00"}, "", False),
    *(
        ("events", {"remind": day, "at": "07:30"}, f"&reminder={day}d@07:30", True)
        for day in "01234567"
    ),
    ("events", {"calendar_lang": "en"}, "&lang=en", True),
    (
        "events",
        {
            "types": ["exam", "meeting"],
            "subject": "Matematyka",
            "remind": "1",
            "at": "18:00",
            "calendar_lang": "en",
        },
        "&types=exam,meeting&subjects=Matematyka&reminder=1d@18:00&lang=en",
        True,
    ),
    ("homework", {}, "", False),
    ("homework", {"subject": "Matematyka"}, "&subjects=Matematyka", True),
    ("homework", {"remind": "2", "at": "20:00"}, "&reminder=2d@20:00", True),
    ("homework", {"calendar_lang": "en"}, "&lang=en", True),
]


@pytest.mark.usefixtures("frozen_time")
@pytest.mark.parametrize(("kind", "fields", "typed", "changes"), CHOICES)
def test_the_link_gives_what_the_typed_parameters_give(
    page, kind, fields, typed, changes
):
    response = _open(page, kind, make=True, **fields)

    link = _built(response)
    plain = _plain(page, kind)
    assert response.status_code == 200
    assert link == plain + typed
    built = page.get(link.removeprefix(ORIGIN))
    by_hand = page.get((plain + typed).removeprefix(ORIGIN))
    unfiltered = page.get(plain.removeprefix(ORIGIN))
    assert built.status_code == by_hand.status_code == unfiltered.status_code == 200
    assert built.data == by_hand.data
    assert (built.data != unfiltered.data) is changes


def test_the_result_has_a_subscribe_link_and_a_qr_code_of_it(page):
    response = _open(page, "events", types="exam", make=True)

    webcal = _built(response).replace("http://", "webcal://")
    assert f'href="{html.escape(webcal)}"' in response.text
    qr = segno.make(webcal, error="m").svg_inline(
        dark="#000", light="#fff", omitsize=True, border=4
    )
    assert response.text.count(qr) == 1
    assert 'id="result"' in response.text


def test_the_form_keeps_what_was_chosen(page):
    response = _open(
        page,
        "events",
        types=["quiz"],
        subject="Biologia",
        remind="3",
        at="06:45",
        calendar_lang="en",
        make=True,
    )

    for chosen in (
        f'<option value="{_fid()}" selected',
        'name="feed" value="events" checked',
        'name="types" value="quiz" checked',
        'name="subject" value="Biologia" checked',
        '<option value="3" selected',
        'name="at" type="time" value="06:45"',
        'name="calendar_lang" value="en" checked',
    ):
        assert chosen in response.text


def test_behind_a_proxy_path_the_form_and_the_link_keep_it(clock, librus):
    librus.add_all()
    client = _client(clock, public_url=f"{HTTPS_HOST}/cal")

    response = _open(client, "homework", subject="Biologia", make=True)

    first, options = _forms(response)
    assert 'action="/cal/subscribe#builder"' in first
    assert 'action="/cal/subscribe#result"' in options
    assert _built(response).startswith(f"{HTTPS_HOST}/cal/feeds/{_fid()}/homework.ics?")
    assert _built(response).endswith("&subjects=Biologia")
    assert "webcal://feeds.example/cal/feeds/" in response.text


@pytest.mark.parametrize("mode", ["per-feed", "shared"])
def test_the_link_carries_the_token_of_its_mode(clock, librus, mode):
    librus.add_all()
    client = _client(clock, feed_tokens_mode=mode)
    settings = _settings(client)

    link = _built(_open(client, cancelled="show", make=True))

    token = feed_token(settings, _fid(), "calendar")
    assert link.endswith(f"/calendar.ics?token={token}&cancelled=show")
    assert (token == TEST_ACCESS_TOKEN) is (mode == "shared")


def test_without_auth_the_filters_start_the_query(clock, librus):
    librus.add_all()
    client = _client(clock, access_token="", require_auth=False)

    link = _built(_open(client, cancelled="show", make=True))

    fid = _fid(settings=_settings(client))
    assert link == f"{ORIGIN}/feeds/{fid}/calendar.ics?cancelled=show"


def test_the_default_language_of_the_server_is_preselected_and_not_written(
    clock, librus
):
    librus.add_all()
    client = _client(clock, feed_lang="en")

    response = _open(client, make=True, calendar_lang="en")

    assert 'name="calendar_lang" value="en" checked' in response.text
    assert _built(response) == _plain(client, "calendar")
    assert "&lang=pl" in _built(_open(client, make=True, calendar_lang="pl"))


@pytest.mark.parametrize(
    ("kind", "fields", "said"),
    [
        ("events", {"remind": "1", "at": ""}, "Podaj godzinę"),
        ("homework", {"remind": "1", "at": "25:00"}, "Podaj godzinę"),
        ("calendar", {"subject": [f"s{i}" for i in range(21)]}, "najwyżej 20"),
        ("events", {"types": "lunch"}, "Nie można utworzyć linku"),
        ("calendar", {"cancelled": "maybe"}, "Nie można utworzyć linku"),
        ("calendar", {"calendar_lang": "de"}, "Nie można utworzyć linku"),
    ],
)
def test_a_choice_the_feeds_would_refuse_gives_no_link(page, kind, fields, said):
    response = _open(page, kind, make=True, **fields)

    assert response.status_code == 400
    assert said in response.text
    assert 'role="alert"' in response.text
    assert _built(response) is None
    _assert_private_headers(response)


def test_a_link_too_long_to_serve_is_refused(page):
    names = [f"{i:02}" + "ż" * 60 for i in range(20)]

    response = _open(page, subject=names, make=True)

    assert response.status_code == 400
    assert "najwyżej 20" in response.text
    assert _built(response) is None


@pytest.mark.parametrize(
    "query",
    [
        {"child": "nobody", "feed": "calendar"},
        {"child": "", "feed": "events", "make": "1"},
        {"child": "FID", "feed": "grades"},
    ],
)
def test_an_unknown_child_or_feed_shows_the_first_step_only(page, librus, query):
    if query["child"] == "FID":
        query["child"] = _fid()

    response = page.get(PAGE, query_string=query, headers=BEARER)

    assert response.status_code == 200
    assert len(_forms(response)) == 1
    assert _built(response) is None
    assert not [c for c in librus.mock.calls if c.request.url.endswith("/Subjects")]


def test_signed_out_it_only_asks_for_the_token(page, librus):
    response = page.get(PAGE, query_string={"child": _fid(), "feed": "calendar"})

    assert response.status_code == 401
    assert _fields(_forms(response)[0]) == {"token"}
    assert not librus.mock.calls


@pytest.mark.parametrize(
    ("lang", "words"),
    [
        ("pl", ["Własny link", "Dziecko", "Rodzaje wpisów", "Przedmioty"]),
        ("en", ["Custom link", "Child", "Entry types", "Subjects"]),
    ],
)
def test_the_labels_follow_the_page_language(page, lang, words):
    response = _open(page, "events", lang=lang)

    for word in words:
        assert word in response.text
    for form in _forms(response):
        assert f'<input type="hidden" name="lang" value="{lang}">' in form


def test_it_has_no_inline_handlers_and_logs_no_token(page, caplog):
    caplog.set_level(logging.DEBUG)

    response = _open(page, "events", types="exam", make=True)

    _assert_private_headers(response)
    assert not re.search(r"<[^>]+\s(style|on[a-z]+)=", response.text)
    token = _built(response).split("token=")[1].split("&")[0]
    assert token not in caplog.text
    assert TEST_ACCESS_TOKEN not in caplog.text
    assert quote(TEST_ACCESS_TOKEN) not in caplog.text
