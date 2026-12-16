"""Guards the public repo: fixtures and golden files must stay synthetic.

Everything under tests/fixtures and tests/golden is scanned for emails, phone numbers, token-like
strings and names that are not on the reviewed list of invented ones. A new fixture that trips a
rule must be redacted, or (for a new invented name) added to SYNTHETIC_NAMES in the same review.
"""

import json
import re
from pathlib import Path

import pytest

TESTS = Path(__file__).parent
SCANNED = [
    p
    for root in ("fixtures", "golden")
    for p in sorted((TESTS / root).rglob("*"))
    if p.is_file()
]

# Names invented for these tests. Anything else under a name key is refused until a human reviews it.
SYNTHETIC_NAMES = {
    "Ala Testowa",
    "Bartek Przykładowy",
    "Zofia",
    "Wzorcowa",
    "Jan",
    "Przykładowy",
    "Ewa",
    "Fikcyjna",
}
NAME_KEYS = {"FirstName", "LastName", "studentName"}

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# Polish and international numbers: 9 digits (optionally grouped) with an optional +48 / 0048 prefix.
PHONE = re.compile(
    r"(?<![\w-])(?:\+|00)?(?:48[ -]?)?\d{3}[ -]?\d{3}[ -]?\d{3}(?![\w-])"
)
JWT = re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}(?:\.[A-Za-z0-9_-]*)?")
LONG_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_+/=-])[A-Za-z0-9_+/=-]{32,}(?![A-Za-z0-9_+/=-])"
)
BEARER = re.compile(r"Bearer\s+\S{20,}")
# Event UIDs in the golden files look like an email; these two exact shapes (v1 readable, v2 SHA-1, both on
# our reserved .invalid domain) are fine.
GENERATED_UID = re.compile(
    r"(?:librus-[a-z0-9-]+|(?<![A-Za-z0-9])[0-9a-f]{40})@school-ical-pl\.invalid"
)


def findings(text: str) -> list[str]:
    text = GENERATED_UID.sub("<uid>", text)
    found = [f"email {m}" for m in EMAIL.findall(text)]
    found += [f"phone {m.group()!r}" for m in PHONE.finditer(text)]
    found += [f"jwt {m.group()[:12]}..." for m in JWT.finditer(text)]
    found += [f"long token {m.group()[:12]}..." for m in LONG_TOKEN.finditer(text)]
    found += [f"bearer {m.group()[:12]}..." for m in BEARER.finditer(text)]
    return found


def test_there_are_fixtures_to_scan():
    assert len(SCANNED) >= 15


@pytest.mark.parametrize("path", SCANNED, ids=lambda p: str(p.relative_to(TESTS)))
def test_no_emails_phones_or_tokens(path):
    assert findings(path.read_text(encoding="utf-8")) == []


def _names(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in NAME_KEYS and isinstance(item, str):
                yield item
            yield from _names(item)
    elif isinstance(value, list):
        for item in value:
            yield from _names(item)


@pytest.mark.parametrize(
    "path",
    [p for p in SCANNED if p.suffix == ".json"],
    ids=lambda p: str(p.relative_to(TESTS)),
)
def test_only_invented_names_appear(path):
    unknown = (
        set(_names(json.loads(path.read_text(encoding="utf-8")))) - SYNTHETIC_NAMES
    )
    assert unknown == set(), f"names not on the synthetic list: {sorted(unknown)}"


def test_golden_files_contain_only_invented_names():
    # Names show up in PRODID, X-WR-CALNAME, SUMMARY and DESCRIPTION; check the capitalised words that look like names.
    allowed_words = {word for name in SYNTHETIC_NAMES for word in name.split()}
    for path in (TESTS / "golden").glob("*.ics"):
        text = (
            path.read_bytes().decode("utf-8").replace("\r\n ", "")
        )  # unfold long lines (read_text would turn CRLF into LF)
        for match in re.finditer(
            r"(?:Nauczyciel: |DESCRIPTION:)([A-ZŁŚŻŹĆŃÓ][a-ząćęłńóśźż]+) ([A-ZŁŚŻŹĆŃÓ][a-ząćęłńóśźż]+)(?![a-ząćęłńóśźż])",
            text,
        ):
            assert (
                match.group(1) in allowed_words and match.group(2) in allowed_words
            ), match.group(0)


# The detectors themselves must not rot into always-green checks.


@pytest.mark.parametrize(
    ("sample", "kind"),
    [
        ("parent.name@gmail.com", "email"),
        ("kontakt: +48 601 234 567", "phone"),
        ("tel 601234567", "phone"),
        ("601-234-567", "phone"),
        ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc", "jwt"),
        ("token=" + "A1b2C3d4" * 5, "long token"),
        ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz", "bearer"),
    ],
)
def test_the_detectors_catch_what_they_are_meant_to(sample, kind):
    assert any(f.startswith(kind) for f in findings(sample)), sample


@pytest.mark.parametrize(
    "sample",
    [
        "UID:librus-7000101-2026-03-04-3@school-ical-pl.invalid",
        f"UID:{'0123456789' * 4}@school-ical-pl.invalid",
        "DTSTART;TZID=Europe/Warsaw:20260304T095000",
        "fake-portal-access-1",
        "7000101",
        "2026-03-04 10:00:00",
    ],
)
def test_the_detectors_leave_synthetic_values_alone(sample):
    assert findings(sample) == []
