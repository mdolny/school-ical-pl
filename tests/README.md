# Tests

Characterization tests of the app as it was before the refactor (T2 only moved the code into `src/school_ical_pl/`): they pin today's behaviour (including known defects) so
that the refactor can be checked against them. They use no network and no real data.

```sh
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt --group pyproject.toml:dev
.venv/bin/python -m pytest --cov --cov-report=term-missing      # the same command CI runs
UPDATE_GOLDEN=1 .venv/bin/python -m pytest tests/test_feeds_golden.py   # rewrite tests/golden/*.ics, then review the diff
```

- `fixtures/`: invented portal and API responses. Every name, id and token is synthetic;
  `test_fixture_redaction.py` fails on emails, phone numbers, JWT-like or long token-like strings, and
  on person names that are not on its reviewed list.
- `golden/`: `calendar.ics` and `events.ics` for the frozen time 2026-03-04 10:00 Europe/Warsaw, with v1
  UIDs, and `*_v2.ics` with v2 UIDs; the two differ in the UID lines only.
- `test_known_defects.py`: the correct behaviour for known bugs, marked `xfail(strict=True)`. The
  step that fixes a bug must remove its marker in the same PR.
- `conftest.py` builds the app with `create_app(settings, clock=...)` from fake settings, with a fake
  monotonic clock; `test_package_layout.py` covers `Settings`, the factory, import without side effects
  and the `app.py` shim.
