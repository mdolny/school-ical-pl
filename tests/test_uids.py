"""The two UID schemes (step 9, UID_SCHEME). v1 is pinned by the v1 golden files and test_rfc5545."""

import dataclasses
import hashlib

import pytest
from conftest import LOGIN, LOGIN_2, TEST_ACCESS_TOKEN, TEST_SETTINGS

from school_ical_pl import uids
from school_ical_pl.config import Settings
from school_ical_pl.models import Lesson
from school_ical_pl.web.app import create_app

ENV = {
    "LIBRUS_EMAIL": "parent@example.invalid",
    "LIBRUS_PASS": "x",
    "ACCESS_TOKEN": TEST_ACCESS_TOKEN,
}
V2 = dataclasses.replace(TEST_SETTINGS, uid_scheme="v2")
DOMAIN = V2.uid_domain


def _lesson(subject="Matematyka", teacher="Jan A", number=1, **kwargs):
    return Lesson(
        date_key="2026-03-04",
        hour_from="08:00",
        hour_to="08:45",
        subject=subject,
        teacher=teacher,
        number=number,
        substitution=False,
        **kwargs,
    )


def _v2(*lessons, settings=V2, login=LOGIN):
    return uids.lesson_uids(lessons, settings, login)


def _sha1(text):
    return hashlib.sha1(text.encode()).hexdigest()


# --- The setting ------------------------------------------------------------------------------


def test_new_installs_get_v2_and_v1_is_opt_in():
    assert (
        Settings(librus_email="a@example.invalid", librus_pass="x").uid_scheme == "v2"
    )
    assert Settings.from_env(ENV).uid_scheme == "v2"
    assert Settings.from_env({**ENV, "UID_SCHEME": "v1"}).uid_scheme == "v1"


@pytest.mark.parametrize("value", ["v3", "V1", ""])
def test_an_unknown_scheme_is_refused(caplog, value):
    with pytest.raises(SystemExit):
        Settings.from_env({**ENV, "UID_SCHEME": value})
    assert "UID_SCHEME must be v1 or v2" in caplog.text
    with pytest.raises(ValueError, match="UID_SCHEME"):
        create_app(dataclasses.replace(TEST_SETTINGS, uid_scheme=value))


# --- v2 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["exam", "meeting", "freeday"])
def test_an_event_uid_is_the_hash_of_account_child_kind_and_upstream_id(kind):
    uid = uids.event_uid(V2, LOGIN, kind, 5001)

    assert uid == f"{_sha1(f'parent@example.invalid|{LOGIN}|{kind}|5001')}@{DOMAIN}"


def test_a_lesson_alone_in_its_slot_hashes_the_date_and_number_only():
    slot = f"parent@example.invalid|{LOGIN}|lesson|2026-03-04|3"

    uid = _v2(_lesson(number=3, subject_id=11, teacher_id=21))

    assert uid == [f"{_sha1(slot)}@{DOMAIN}"]


def test_parallel_lessons_add_the_subject_and_teacher():
    with_ids = _v2(
        _lesson(number=3, subject_id=11, teacher_id=21),
        _lesson(number=3, subject_id=11, teacher_id=22),
    )
    without_ids = _v2(_lesson(number=3), _lesson(teacher="Ewa B", number=3))

    slot = f"parent@example.invalid|{LOGIN}|lesson|2026-03-04|3"
    names = "|".join(_sha1(name)[:8] for name in ("Matematyka", "Jan A"))
    assert with_ids == [f"{_sha1(f'{slot}|11|{t}')}@{DOMAIN}" for t in (21, 22)]
    assert without_ids[0] == f"{_sha1(f'{slot}|{names}')}@{DOMAIN}"


@pytest.mark.parametrize("scheme", ["v1", "v2"])
def test_a_substitute_teacher_in_a_solo_slot_keeps_the_uid(scheme):
    settings = dataclasses.replace(TEST_SETTINGS, uid_scheme=scheme)
    usual = _lesson(subject_id=11, teacher_id=21)
    substitute = dataclasses.replace(
        usual, teacher="Ewa B", teacher_id=22, substitution=True
    )

    assert _v2(substitute, settings=settings) == _v2(usual, settings=settings)


def test_a_v2_uid_survives_what_is_not_the_events_identity():
    lesson = _lesson(subject_id=11, teacher_id=21)
    before = _v2(lesson)
    other_settings = dataclasses.replace(
        V2, access_token="another-token-" * 3, librus_email=" Parent@Example.INVALID "
    )
    renamed = dataclasses.replace(
        lesson, subject="Matma", teacher="Jan B", substitution=True, hour_to="08:40"
    )

    assert _v2(renamed, settings=other_settings) == before


def test_a_v2_uid_differs_per_account_child_kind_and_domain():
    other_account = dataclasses.replace(V2, librus_email="other@example.invalid")
    other_domain = dataclasses.replace(V2, uid_domain="family.example")
    found = [
        uids.event_uid(V2, LOGIN, "exam", 1),
        uids.event_uid(V2, LOGIN_2, "exam", 1),
        uids.event_uid(V2, LOGIN, "meeting", 1),
        uids.event_uid(other_account, LOGIN, "exam", 1),
    ]

    assert len(set(found)) == len(found)
    assert uids.event_uid(other_domain, LOGIN, "exam", 1) == found[0].replace(
        DOMAIN, "family.example"
    )


def test_a_parallel_v2_lesson_uid_does_not_depend_on_which_lessons_share_the_slot():
    one, two, three = (_lesson(teacher_id=t) for t in (21, 22, 23))

    assert _v2(one, two)[0] == _v2(one, three)[0]
    assert len(set(_v2(one, two, three))) == 3


def test_identical_v2_lessons_still_get_distinct_uids():
    assert len(set(_v2(_lesson(), _lesson(), _lesson()))) == 3


def test_v1_uids_are_the_ones_subscribers_already_have():
    assert uids.event_uid(TEST_SETTINGS, LOGIN, "exam", 5001) == (
        f"librus-event-{LOGIN}-5001@{DOMAIN}"
    )
    assert uids.event_uid(TEST_SETTINGS, LOGIN, "meeting", 6001) == (
        f"librus-ptc-{LOGIN}-6001@{DOMAIN}"
    )
    assert uids.event_uid(TEST_SETTINGS, LOGIN, "freeday", 7001) == (
        f"librus-freeday-{LOGIN}-7001@{DOMAIN}"
    )
    assert uids.lesson_uids([_lesson()], TEST_SETTINGS, LOGIN) == [
        f"librus-{LOGIN}-2026-03-04-1@{DOMAIN}"
    ]


# --- Cancelled lessons, which filters can show ----------------------------------------------------


@pytest.mark.parametrize("scheme", ["v1", "v2"])
def test_cancelled_lessons_never_change_the_uid_of_a_lesson_that_takes_place(scheme):
    settings = dataclasses.replace(TEST_SETTINGS, uid_scheme=scheme)
    lesson = _lesson(subject_id=11, teacher_id=21)
    gone = dataclasses.replace(lesson, cancelled=True)

    active_only = _v2(lesson, settings=settings)
    with_gone = _v2(gone, lesson, settings=settings)

    assert with_gone[1] == active_only[0] != with_gone[0]


@pytest.mark.parametrize("scheme", ["v1", "v2"])
def test_a_cancelled_lesson_keeps_the_uid_it_had(scheme):
    settings = dataclasses.replace(TEST_SETTINGS, uid_scheme=scheme)
    one, two = _lesson(teacher_id=21), _lesson(teacher_id=22)

    alone = _v2(one, settings=settings)
    pair = _v2(one, two, settings=settings)

    cancelled = dataclasses.replace(one, cancelled=True)
    assert _v2(cancelled, settings=settings) == alone
    cancelled_two = dataclasses.replace(two, cancelled=True)
    assert _v2(one, cancelled_two, settings=settings)[1] == pair[1]
