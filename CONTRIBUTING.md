# Contributing

Thanks for helping. Please read the [disclaimer in the README](README.md#school-ical-pl) first:
this is an unofficial project. To report a security problem, follow [SECURITY.md](SECURITY.md), not a
public issue.

## Workflow (GitHub Flow)

1. Branch from `main` (`feat/<topic>`, `fix/<topic>`, `docs/<topic>`, ...). Keep one change per branch.
2. Open a pull request to `main`. `main` takes no direct pushes or force-pushes.
3. The pull request is merged with **squash merge** only (linear history), after:
   - **all 5 required checks pass**, on a branch that is up to date with `main`:

     | Check | What it runs |
     |---|---|
     | `Lint (ruff)` | `ruff check .` and `python scripts/check_lock.py` |
     | `Tests (pytest)` | `python -m pytest --cov --cov-report=term-missing` |
     | `Types (mypy --strict)` | `mypy --strict src/school_ical_pl` |
     | `Dependency audit (pip-audit)` | `pip-audit` on `requirements.lock` |
     | `Secret scan (gitleaks)` | `gitleaks` over the full history |

   - every review conversation is resolved.

Workflow runs on pull requests from outside contributors wait for a maintainer's approval before they run.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/): `type: summary` in the imperative,
for example `fix: keep id-less homework UIDs stable when items are reordered`. Types used here:
`feat`, `fix`, `docs`, `test`, `refactor`, `build`, `ci`, `chore`. Mark a breaking change with `!`
(`feat!: ...`) and describe the upgrade step in the body. The squash commit takes the pull request
title, so give the title the same form.

If a change is visible to users (a setting, a feed, a URL, an upgrade step), add it under
`## Unreleased` in [CHANGELOG.md](CHANGELOG.md).

## Test data is always invented

The repository is public. Fixtures, golden files, examples, logs and screenshots must **never** contain
real Librus data:

- no real names of children, parents or teachers, no logins, emails, phone numbers, class or school
  names;
- no tokens, passwords, cookies or feed URLs with a real `token=`;
- no raw API or portal responses copied from a real account, not even "redacted by hand".

Write fixtures by hand with invented values, or replace **every** value of a captured response
(names, ids, dates that identify a person, free text) before it leaves your machine.
`tests/test_fixture_redaction.py` scans `tests/fixtures/` and `tests/golden/`, and fails on emails,
phone numbers, JWT-like and long token-like strings, and on person names that are not on its
`SYNTHETIC_NAMES` list. A new invented name goes onto that list in the same pull request, where a reviewer
checks it. More on the fixtures in [tests/README.md](tests/README.md).

If real data was committed by mistake, do not just delete it in a new commit: it stays in the history.
Report it privately as in [SECURITY.md](SECURITY.md).

## Local setup and checks

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python --require-hashes --no-deps -r requirements-dev.lock
```

Then, before you push:

```sh
.venv/bin/python -m pytest --cov --cov-report=term-missing   # tests, as in CI
.venv/bin/mypy --strict src/school_ical_pl                    # types
uvx ruff@0.17.7 check .                                       # lint, the version CI pins
python3 scripts/check_lock.py                                 # lockfiles match their inputs
```

Golden calendars are rewritten with
`UPDATE_GOLDEN=1 .venv/bin/python -m pytest tests/test_feeds_golden.py`; review the diff before you
commit it.

## Dependency changes

Runtime dependencies are in `requirements.txt`, and dev tools in the `dev` group of `pyproject.toml`. Both
are pinned to exact versions. After changing either, regenerate the hashed lockfiles from the repository
root and commit them together with the change:

```sh
scripts/lock.sh             # add --upgrade to also move transitive dependencies
```

In CI, the test and type jobs install from `requirements-dev.lock` with `--require-hashes`. Three
tools are pinned in `.github/workflows/ci.yml` instead: ruff and pip-audit are installed with pip
at exact versions (no hashes), and gitleaks is a release binary checked against its checksum.
pip-audit checks `requirements.lock`. `scripts/check_lock.py` fails the `Lint (ruff)` check when a
lockfile no longer matches its inputs. Dependabot opens grouped
update pull requests; they follow the same rules.

## License

By contributing, you agree that your contribution is licensed under the [GPL-3.0](LICENSE), the license
of this project.
