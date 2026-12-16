# school-ical-pl

Librus Synergia to iCalendar bridge. Fetches school timetables and events from
[Librus Synergia](https://synergia.librus.pl) and serves them as subscribable
`.ics` calendar feeds compatible with Google Calendar, Apple Calendar, Outlook,
and any other iCal-compatible app.

> **Unofficial project.** This is an independent community project. It is not
> affiliated with, endorsed by or supported by LIBRUS Sp. z o.o. It uses
> undocumented interfaces of the Librus parent portal, which can change or stop
> working at any time. Run it only for your own account, on a machine you
> control. You use it at your own risk.

## Features

- **Timetable calendar** — weekly lesson schedule with teacher names, substitution
  class markers, and cancelled lesson filtering
- **Events calendar** — exams (sprawdziany), quizzes (kartkówki), projects,
  parent-teacher conferences, and school free days
- Automatic token refresh and in-memory caching
- Single-container Docker setup, built from source

## Quick start

1. Clone the repository:
   ```bash
   git clone https://github.com/mdolny/school-ical-pl.git
   cd school-ical-pl
   ```

2. Create a `.env` file from the sample and make it private:
   ```bash
   cp .env.sample .env
   chmod 600 .env
   ```

3. Edit `.env` with your Librus parent portal credentials and an access token:
   ```
   LIBRUS_EMAIL=your_portal_email@example.com
   LIBRUS_PASS=your_portal_password
   ACCESS_TOKEN=<output of: python3 -c "import secrets; print(secrets.token_urlsafe(32))">
   ```

4. Build and start the service:
   ```bash
   docker compose up -d --build
   ```

The service listens on `http://127.0.0.1:8082` (this machine only). To reach it
from other devices or calendar services, put an HTTPS reverse proxy in front of it.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `LIBRUS_EMAIL` | *(required)* | Librus portal email |
| `LIBRUS_PASS` | *(required)* | Librus portal password |
| `TIMEZONE` | `Europe/Warsaw` | Timezone for calendar events |
| `WEEKS_AHEAD` | `4` | Number of weeks to fetch ahead |
| `CACHE_TTL_SECONDS` | `1800` | How long timetables, exams and meetings are cached, in seconds. At least 1800 (30 min): a lower value is raised to it. |
| `ACCESS_TOKEN` | *(required)* | Secret token for feed URLs. All endpoints except `/health` require `?token=<value>`. |
| `REQUIRE_AUTH` | `true` | When `true`, the service refuses to start without `ACCESS_TOKEN`. Set to `false` only for local development. |
| `UID_DOMAIN` | `school-ical-pl.invalid` | Domain part of event UIDs. Keep it stable once calendars are subscribed: changing it makes calendar apps re-create every event. |

## API endpoints

| Endpoint | Auth | Description |
|---|---|---|
| `GET /?token=<TOKEN>` | yes | Lists all child accounts with calendar URLs |
| `GET /<login>/calendar.ics?token=<TOKEN>` | yes | Timetable calendar for a child |
| `GET /<login>/events.ics?token=<TOKEN>` | yes | Events calendar (exams, meetings, free days) |
| `GET /health` | no | Basic health check (returns `{"status":"ok"}`). Pass `?token=<TOKEN>` for login and breaker state and the age of each feed's data. |

## Calendar subscription

1. Generate a token and set it in `.env`:
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
2. Visit `/?token=<TOKEN>` to get the subscription URLs with the token
   already embedded.
3. Copy the URL and add it as a calendar subscription:
   - **Google Calendar** — Settings → Add calendar → From URL
   - **Apple Calendar** — File → New Calendar Subscription
   - **Outlook** — Add calendar → Subscribe from web

Calendar apps fetch the feed on their own schedule. Anyone with a feed URL can
read it, so treat the URL like a password.

## Caching

| Data | Kept for |
|---|---|
| Timetables, exams, meetings | `CACHE_TTL_SECONDS` (30 min) |
| School free days, child list | 24 h |
| Subject, teacher and category names | 4 h |

Older data is refreshed on the next request, in the background (the image runs one gunicorn worker
with 4 threads). While Librus cannot be reached the old data is served, for up to 7 days; after that
the feed answers 503. A request that has spent 40 s on a slow Librus starts no new load, but the one
already running finishes, with any token renewal and login it needs: in the worst case an answer
takes about 130 s on a cold start and about 3 minutes (173 s) after 8 idle days. What it has fetched
is kept for the next request. The cache is in memory, so a restart empties it.

## Event types

The events calendar includes the following, each prefixed with a tag:

| Prefix | Source | Example |
|---|---|---|
| `[Sprawdzian]` | Exams | `[Sprawdzian] Matematyka - Figury geometryczne` |
| `[Kartkówka]` | Quizzes | `[Kartkówka] Historia - XVII wiek` |
| `[Projekt]` | Projects | `[Projekt] Fizyka - Doświadczenie` |
| `[Zebranie]` | Parent-teacher conferences | `[Zebranie] Podsumowanie semestru` |
| `[Wolne]` | School free days | `[Wolne] Ferie zimowe` |

## Security

- **Auth required by default** — the service will not start without `ACCESS_TOKEN`
  unless `REQUIRE_AUTH=false` is explicitly set (intended for local dev only).
- **Constant-time token comparison** — prevents timing attacks on the auth token.
- **Minimal public `/health`** — only returns `{"status":"ok"}`. Detailed diagnostics
  (child names, cache age, breaker state) require a valid token.
- **Generic error responses** — client-facing errors never leak internal details;
  full exceptions are logged server-side only.
- **Hardened container** — runs as non-root user, read-only filesystem, all Linux
  capabilities dropped, `no-new-privileges` enforced, port bound to `127.0.0.1`.
- **CI checks** — Ruff (lint), pip-audit (dependency CVEs) and Gitleaks (secret
  scanning) run on every push and pull request.
- **Pinned dependencies** — Python packages pinned to exact versions;
  GitHub Actions pinned by commit SHA.

## Code layout

`app.py` is a thin entry point (`gunicorn app:app`); the code is in `src/school_ical_pl/`:
`config.py` (Settings from the environment, Librus constants), `portal.py` (portal login, tokens, child
accounts, runtime state), `api.py` (API calls, lookup tables), `parse.py` (Librus JSON to typed models),
`errors.py` (the error classes and the HTTP-status mapping), `http.py` (GET with retries), `cache.py`
(TTL, stale data, one fetch per key), `calendars.py`
(calendar skeleton, event stamps, time zones, lesson UIDs), `models.py` (the dataclasses: `Exam`, `Meeting`, `FreeDay`, `Lesson`, `Window`, `Lookups`, ...), `feeds.py`
(the two iCalendar builders, which consume the models), `web/` (`create_app` factory and routes).
Importing the package reads no environment and starts nothing.

Failure handling: an upstream error never produces an empty calendar. A feed is then built from older
data or served from the last good copy (with a `Warning: 110` header), or answered with 503 and
`Retry-After` (300 s, or what Librus asked for). GETs get three tries for timeouts, 5xx and a short
`Retry-After`; login and token POSTs are never retried.
A 401 first renews the API token, then the portal token, and only then logs in with the password;
password logins back off 15 min, 1 h, then 6 h after a refusal (60 s after a timeout or 5xx).

Types are checked in CI with `mypy --strict src/school_ical_pl` (pinned in the `dev` group of `pyproject.toml`).

## License

[GPL-3.0](LICENSE).

## Credits

Authentication flow reverse-engineered by the
[szkolny-eu](https://github.com/szkolny-eu/szkolny-android) project.
