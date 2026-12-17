# Security policy

## Supported versions

| Version | Supported |
|---|---|
| Latest `1.x` release | Yes |
| Older `1.x` releases | No: upgrade to the latest `1.x` first |
| `0.x` and unreleased builds | No |

Fixes are released as a new `1.x` version of the image `ghcr.io/mdolny/school-ical-pl` (see
[CHANGELOG.md](CHANGELOG.md)).

## Reporting a vulnerability

Report it **privately** through GitHub private vulnerability reporting:
[Report a vulnerability](https://github.com/mdolny/school-ical-pl/security/advisories/new) (also under
the repository's **Security** tab). Please do not open a public issue, pull request or discussion for it.

Include:

- the version or image tag, and how you run it (compose, `docker run`, behind a reverse proxy or not);
- the steps to reproduce, and what an attacker gains;
- a proof of concept on **invented data**, if you have one.

**Never include real credentials or real data.** That means no Librus logins or passwords,
`ACCESS_TOKEN` values, feed URLs with their tokens, API or portal tokens, and nothing about real
children or parents: names, classes, timetables, grades or school names. Replace them with invented
values, as the test fixtures do (see [CONTRIBUTING.md](CONTRIBUTING.md#test-data-is-always-invented)).
If real data has already reached a report by mistake, say so in the report, so it can be deleted.

This is a volunteer project. Reports are handled on a best-effort basis. You get an answer in the
advisory thread, a fix is coordinated there, and you are credited in the advisory unless you prefer
not to be.

## Scope

In scope:

- the application code in `src/school_ical_pl/` and `app.py`;
- the container image and the `Dockerfile`, `docker-compose.yml` and `gunicorn.conf.py` shipped here;
- the CI and release workflows in `.github/workflows/`, and the published image's supply chain.

Examples: reading a feed without its token, a token or Librus credential leaking into logs, responses or
feed contents, a way around the loopback rule for `REQUIRE_AUTH=false` described in the
[README](README.md#running-without-auth), or injection into the generated calendars.

Out of scope:

- Librus Synergia itself and its API. Report those to LIBRUS Sp. z o.o.; this project is not affiliated
  with it.
- Anyone who already holds a feed URL or `ACCESS_TOKEN`: by design, they can read that feed. Revoking
  links is described in the [README](README.md#revoking-a-link).
- Deployments that ignore the README: `REQUIRE_AUTH=false` behind a reverse proxy, a port published
  beyond `127.0.0.1` without HTTPS, or a proxy that logs query strings.
- Volumetric denial of service, and findings that only come from automated scanners with no shown impact.
