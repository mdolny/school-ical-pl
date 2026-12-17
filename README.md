# school-ical-pl

Librus Synergia to iCalendar bridge. Fetches school timetables and events from
[Librus Synergia](https://synergia.librus.pl) and serves them as subscribable
`.ics` calendar feeds compatible with Google Calendar, Apple Calendar, Outlook,
and any other iCal-compatible app.

> **Unofficial project, no warranty.**
>
> - **Not Librus:** this is an independent community project. It is not affiliated with, endorsed by or
>   supported by LIBRUS Sp. z o.o.
> - **Your own account only:** it signs in with a parent's own Librus Synergia account and reads data through
>   an unofficial, undocumented API. That API can change or stop working at any time, without notice.
> - **Your responsibility:** you use it at your own risk. Check that your use is allowed by the Librus terms of
>   service and your school's rules. Run it only for your own account, on a machine you control.
> - **No warranty:** the software is provided "as is", without any warranty, as stated in sections 15 and 16
>   of the [GPL-3.0 license](LICENSE).

## Features

- **Timetable calendar** — weekly lesson schedule with teacher names, substitution
  class markers, and cancelled lesson filtering
- **Events calendar** — exams (sprawdziany), quizzes (kartkówki), projects,
  parent-teacher conferences, and school free days
- **Homework calendar** — assignments on their due date (where Librus offers the list)
- Automatic token refresh and in-memory caching
- Single-container Docker setup, built from source

## Quick start

You need Docker with the Compose plugin. Nothing has to be cloned: the released image comes from
`ghcr.io/mdolny/school-ical-pl`.

1. Download the compose file and the settings template of the release into their own folder. `cp -n`
   creates `.env` from the template only if there is none yet, so existing settings are never overwritten:
   ```bash
   mkdir -p school-ical-pl && cd school-ical-pl || exit 1
   curl -fsSLO https://raw.githubusercontent.com/mdolny/school-ical-pl/v1.1.0/docker-compose.yml
   curl -fsSLO https://raw.githubusercontent.com/mdolny/school-ical-pl/v1.1.0/.env.sample
   cp -n .env.sample .env
   chmod 600 .env
   ```

2. Edit `.env` with your Librus parent portal credentials and an access token:
   ```
   LIBRUS_EMAIL=your_portal_email@example.com
   LIBRUS_PASS=your_portal_password
   ACCESS_TOKEN=<output of: python3 -c "import secrets; print(secrets.token_urlsafe(32))">
   ```

   `ACCESS_TOKEN` needs at least 32 characters, or the service does not start.

3. Pull and start the service:
   ```bash
   docker compose pull && docker compose up -d
   ```

The service listens on `http://127.0.0.1:8082` (this machine only; see `ports` in
`docker-compose.yml`). To reach it from other devices or calendar services, put an HTTPS reverse
proxy in front of it. Then open `/subscribe` or `/?token=<ACCESS_TOKEN>` for the feed links (see
[Calendar subscription](#calendar-subscription)).

### Image versions

Released versions are published as a multi-arch image (amd64 and arm64) at
`ghcr.io/mdolny/school-ical-pl`, tagged `X.Y.Z`, `X.Y`, `X` and `latest`. `docker-compose.yml` uses
`1.1.0` unless `.env` says otherwise. To pin or change the version, set it in `.env` and pull again:

```bash
echo 'SCHOOL_ICAL_PL_VERSION=1.1.0' >> .env
docker compose pull && docker compose up -d
```

Without compose (local port only, same hardening as `docker-compose.yml`):

```bash
docker run -d --name school-ical --env-file .env -p 127.0.0.1:8082:8080 \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  ghcr.io/mdolny/school-ical-pl:1.1.0
```

### Build from source

```bash
git clone https://github.com/mdolny/school-ical-pl.git
cd school-ical-pl
cp .env.sample .env && chmod 600 .env   # then edit it as in step 2
docker compose up -d --build
```

## Configuration

| Variable | Default | Description |
|---|---|---|
| `LIBRUS_EMAIL` | *(required)* | Librus portal email |
| `LIBRUS_PASS` | *(required)* | Librus portal password |
| `TIMEZONE` | `Europe/Warsaw` | Timezone for calendar events |
| `WEEKS_AHEAD` | `4` | Number of weeks to fetch ahead |
| `CACHE_TTL_SECONDS` | `1800` | How long timetables, exams and meetings are cached, in seconds. At least 1800 (30 min): a lower value is raised to it. |
| `ACCESS_TOKEN` | *(required)* | Secret, at least 32 characters. Opens `/` and the `/health` details, and in `shared` mode every feed. Feed ids and per-feed tokens are derived from it, so changing it changes every feed URL. |
| `PUBLIC_URL` | *(empty)* | The address of the feed links on [`/subscribe`](#subscribe-page): `http(s)://host[:port][/path]`. Set it, with its path if it has one, behind a reverse proxy. Empty: the scheme and host the page was opened on. |
| `FEED_TOKENS_MODE` | `per-feed` | `per-feed`: each feed has its own token, and `ACCESS_TOKEN` opens no feed. `shared` (legacy, will be retired): every feed URL carries `ACCESS_TOKEN`. Use `per-feed`. |
| `FEED_TOKEN_REVISIONS` | *(empty)* | Revokes single feed links in `per-feed` mode: `<feed_id>/<calendar\|events\|homework>=<n>`, comma-separated. See [Revoking a link](#revoking-a-link). |
| `REQUIRE_AUTH` | `true` | When `true`, the service refuses to start without `ACCESS_TOKEN`. `false` is for local development only: the service then refuses to listen on anything but loopback (see below). |
| `UID_DOMAIN` | `school-ical-pl.invalid` | Domain part of event UIDs. Keep it stable once calendars are subscribed: changing it makes calendar apps re-create every event. |
| `UID_SCHEME` | `v2` | How event UIDs are made. `v2`: hashes in which the child's login is not readable. `v1`: the older readable form, which includes the login. See [Event UIDs](#event-uids). |
| `FEED_LANG` | `pl` | Language of the feed labels, `pl` or `en`, when a feed URL says nothing. See [Language](#language). |

## API endpoints

| Endpoint | Token | Description |
|---|---|---|
| `GET /?token=<ACCESS_TOKEN>` | `ACCESS_TOKEN` | Lists the children with their feed ids and feed URLs |
| `GET /feeds/<feed_id>/calendar.ics?token=<TOKEN>` | the feed's | Timetable calendar for a child |
| `GET /feeds/<feed_id>/events.ics?token=<TOKEN>` | the feed's | Events calendar (exams, meetings, free days) |
| `GET /feeds/<feed_id>/homework.ics?token=<TOKEN>` | the feed's | Homework calendar (assignments on their due date) |
| `GET /<login>/calendar.ics?token=<TOKEN>` | the feed's | Older address of the timetable, kept for existing subscriptions |
| `GET /<login>/events.ics?token=<TOKEN>` | the feed's | Older address of the events calendar |
| `GET /subscribe` | `ACCESS_TOKEN`, not in the URL | [Subscribe page](#subscribe-page) with links and QR codes |
| `GET /health` | none | Basic health check (returns `{"status":"ok"}`). Pass `?token=<ACCESS_TOKEN>` for login and breaker state and the age of each feed's data. |

"The feed's" token is `ACCESS_TOKEN` in `shared` mode and that one feed's token in `per-feed` mode.
`feed_id` does not reveal the child's Librus login. A wrong or missing token gets 401, an unknown feed 404.

Feeds carry an `ETag` and `Cache-Control: private, max-age=900`; a request with a matching
`If-None-Match` gets 304. While the service keeps running, the bytes change only when the data
does (the homework feed's "not available" notice also moves to the current day).

## Subscribe page

Open `/subscribe` and enter `ACCESS_TOKEN` (or send it as `Authorization: Bearer`). The page lists
every child's feeds as links and QR codes, in Polish or English (`?lang=en`).

The links point to `PUBLIC_URL`, or else to the address the page was opened on.

**Custom link.** At the bottom of the page, pick a child and a calendar, then what it should hold:
entry types, subjects, cancelled lessons, a reminder and the calendar's language (see
[Filters and reminders](#filters-and-reminders)). The page gives the link and its QR code. It needs
no JavaScript. A subject whose name has a comma cannot be named in a link, so it is not offered.
The chosen options, subject names included, are part of the page address and of the feed URL, so
server logs and browser history show them.

**Behind a reverse proxy, set `PUBLIC_URL`** to the address people use, including its path, for
example `https://example.com/cal`. The proxy may strip that path before it reaches the service.
Sign in through that address: with an `https` `PUBLIC_URL` the sign-in cookie is `Secure`, and a
`PUBLIC_URL` with a path points the sign-in form there.

`FEED_TOKENS_MODE=shared` is a legacy mode that will be retired: every link and QR code holds
`ACCESS_TOKEN`. `per-feed` tokens are recommended.

## Calendar subscription

1. Generate a token and set it in `.env`:
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
2. Visit `/?token=<ACCESS_TOKEN>` to get the subscription URLs with their tokens
   already embedded.
3. Copy the URL and add it as a calendar subscription:
   - **Google Calendar** — Settings → Add calendar → From URL
   - **Apple Calendar** — File → New Calendar Subscription
   - **Outlook** — Add calendar → Subscribe from web

Calendar apps fetch the feed on their own schedule. Anyone with a feed URL can
read it, so treat the URL like a password. The token is in the query string, so
**set your reverse proxy not to log query strings**.

**Upgrading:** `per-feed` is now the default, so subscriptions whose URL carries
`ACCESS_TOKEN` get 401. Set `FEED_TOKENS_MODE=shared` to keep existing links, or
subscribe again with the URLs from `/`. An `ACCESS_TOKEN` shorter than 32 characters now
stops startup; replacing it changes every subscription link, because each `feed_id` is derived
from it.

### Revoking a link

- **One feed** (`per-feed` mode): take its `feed_id` from `/`, set for example
  `FEED_TOKEN_REVISIONS=<feed_id>/events=1` in `.env` and recreate the container
  (`docker compose up -d`). The old link now answers 401; `/` shows the new one.
  To revoke that feed again, raise the number. Keep the entry: removing it
  brings the first link back.
- **All feeds** (either mode): change `ACCESS_TOKEN`. Every URL changes.

### Running without auth

With `REQUIRE_AUTH=false` the service only listens on loopback: `python app.py` binds
`127.0.0.1`, and gunicorn started with `-c gunicorn.conf.py` (or from this directory)
exits if it listens anywhere else. The Docker image listens on all interfaces inside
the container, so it does not start with `REQUIRE_AUTH=false`. Other WSGI servers and
`flask run` are not checked.

## Filters and reminders

Add these to a feed URL, after the token, joined with `&`:

| Parameter | Feed | Values |
|---|---|---|
| `types` | events | Any of `exam,quiz,other,meeting,freeday`, comma-separated. `exam` is a category named *sprawdzian*, *praca klasowa* or *klasówka*, `quiz` one named *kartkówka*, `other` every other homework entry. |
| `subjects` | all three | Subject names as Librus writes them, comma-separated, case ignored (up to 20). In the events feed, meetings and free days stay, and entries without a subject are left out. In the homework feed, assignments without a known subject stay. |
| `cancelled` | calendar | `hide` (default), `show` (marked `[Odwołane]`), `strike` (marked, and `STATUS:CANCELLED`). |
| `reminder` | events, homework | `<days>d@<HH:MM>`, 0 to 7 days before: `1d@18:00` is the day before at 18:00. Off by default. |
| `lang` | all three | `pl` or `en`, see [Language](#language). |

For example `…/events.ics?token=<TOKEN>&types=exam,quiz&reminder=1d@18:00`. An invalid value, a
repeated parameter or one the feed does not take gets 400. Other parameters are ignored.

Percent-encode every non-ASCII character in a feed URL: write `subjects=J%C4%99zyk%20polski` for
*Język polski*. The server rejects an unencoded one with 400.

- A filtered link is not a restriction: whoever has it can change or remove the filters.
- Each calendar app decides whether to ring for reminders in a subscribed calendar (not tried with
  any app).
- If Librus does not give the subject or category names a filter needs, the feed serves its last
  good copy of that filter, or answers 503, rather than leaving entries out.
- A subject or category that the list does not have yet is looked up again. If it is still not
  listed, the entry is kept whatever `types` or `subjects` say (except with no homework type
  chosen), and the log says `PORTAL_CHANGED`.

## Language

Feed labels are Polish by default. Add `lang=en` to a feed URL for English, or set `FEED_LANG=en` to
make English the default; then `lang=pl` gives Polish. Anything else gets 400.

Translated: the calendar name, the title tags (`[Zebranie]`/`[Meeting]`, `[Wolne]`/`[Day off]`,
`[Zadanie]`/`[Homework]`, `[Odwołane]`/`[Cancelled]`, `[Zastępstwo]`/`[Substitute]`), the
description labels, the homework "not available" notice, and reminder texts (they repeat the title).
In English, exam categories read `Exam` and quiz categories `Quiz`.

Not translated: subjects, teachers, topics, contents, names of free days, and other category names.
The language changes no event UID, so switching it updates events instead of adding new ones.

## Homework

`homework.ics` holds one all-day event per assignment on its due date: subject, topic, description
and teacher. The window is the same as for the events feed.

If Librus refuses the list for your account (HTTP 403 or 404, for example a paid add-on), the feed
holds a single notice dated today (*Zadania domowe są niedostępne*) and the other feeds keep
working. Any other failure serves the last good copy or 503, and so does a list in which no entry has a
due date the app can read (`DueDate`, with or without a time). Skipped entries are counted in the log
as `PORTAL_CHANGED`.

The list (`HomeWorkAssignments`) names a lesson, not a subject. The subject is found through the
lesson list (`Lessons`) and the subject names (`Subjects`). When that gives no subject, the
assignment stays, its title has the topic only, and the `subjects` filter keeps it. The log counts
such assignments.

**Verified live on one account** (2026-12-17, response shape only): `HomeWorkAssignments`, `Lessons`
and `Subjects`. Limit: the assignments seen there all shared one lesson.

## Event UIDs

Calendar apps tell events apart by their UID. In `v2` it is a SHA-1 hash of the parent's email
(`LIBRUS_EMAIL`), the child's login, the kind of event and the Librus id, followed by `@UID_DOMAIN`.
Timetable lessons have no id, so their date and lesson number are hashed instead, plus subject and
teacher when lessons share a slot.

**UIDs are not secret.** The login is not readable in them, but it is a hashed input that someone who
knows the parent's email could guess.

**Upgrading:** `v2` is the default. To keep existing events, set `UID_SCHEME=v1` and keep the same
`UID_DOMAIN`; otherwise calendar apps replace every event once. In `v2`:

- changing `LIBRUS_EMAIL` (or `UID_DOMAIN`) re-creates every event;
- a substitute teacher in a parallel lesson (one of several in a slot) changes its UID;
- cancelling one of two parallel lessons changes the UID of the other.

## Caching

| Data | Kept for |
|---|---|
| Timetables, exams, meetings, homework | `CACHE_TTL_SECONDS` (30 min) |
| School free days, child list | 24 h |
| Subject, teacher and category names, lesson list | 4 h |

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

- **Auth required by default** — the service will not start without an `ACCESS_TOKEN`
  of 32 characters or more unless `REQUIRE_AUTH=false` is set (local dev, loopback only).
  The loopback rule does not help when a reverse proxy on the same host (or
  `flask run --host`) forwards requests: with `REQUIRE_AUTH=false` behind a proxy, every
  feed is open to anyone who can reach the proxy.
- **Nothing private in the logs** — tokens, query strings and Librus logins are not
  logged at INFO and above; children's names appear only at DEBUG.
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

To report a vulnerability, see [SECURITY.md](SECURITY.md). Please do not open a public issue for it.

## Code layout

`app.py` is a thin entry point (`gunicorn app:app`); the code is in `src/school_ical_pl/`:
`config.py` (Settings from the environment, Librus constants), `portal.py` (portal login, tokens, child
accounts, runtime state), `api.py` (API calls, lookup tables), `parse.py` (Librus JSON to typed models),
`errors.py` (the error classes and the HTTP-status mapping), `http.py` (GET with retries), `cache.py`
(TTL, stale data, one fetch per key), `calendars.py`
(calendar skeleton, event stamps, time zones, reminders), `filters.py` (feed filters from the query string), `i18n.py` (feed labels in Polish and English), `uids.py` (event UIDs, both schemes), `links.py` (feed ids and link tokens), `models.py` (the dataclasses: `Exam`, `Meeting`, `FreeDay`, `Lesson`, `Window`, `Lookups`, ...), `feeds.py`
(the three iCalendar builders, which consume the models), `web/` (`create_app` factory, routes and
the loopback check). `gunicorn.conf.py` runs that check when gunicorn starts.
Importing the package reads no environment and starts nothing.

Failure handling: an upstream error never produces an empty calendar. A feed is then built from older
data or served from the last good copy (with a `Warning: 110` header), or answered with 503 and
`Retry-After` (300 s, or what Librus asked for). GETs get three tries for timeouts, 5xx and a short
`Retry-After`; login and token POSTs are never retried.
When the portal no longer looks as expected, the log line says `PORTAL_CHANGED` and the step.
A 401 first renews the API token, then the portal token, and only then logs in with the password;
password logins back off 15 min, 1 h, then 6 h after a refusal (60 s after a timeout or 5xx).

Types are checked in CI with `mypy --strict src/school_ical_pl` (pinned in the `dev` group of `pyproject.toml`).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md): branch and pull request rules, the checks to run locally, and
the rule that test data is always invented.

## License

[GPL-3.0](LICENSE). Provided without warranty; see the [disclaimer](#school-ical-pl) at the top.

## Credits

Authentication flow reverse-engineered by the
[szkolny-eu](https://github.com/szkolny-eu/szkolny-android) project.
