# school-ical-pl: PRD (public v1.0)

Status: approved scope, 2026-12-15. Owner decisions: fresh public repo `school-ical-pl`, license GPL-3.0, v1.0 = recommended set + homework feed.
Sources: `../architecture.md` (Architect), `../security.md` (Security), `../review.md` (Reviewer).

## Problem
Parents using the Librus Synergia school portal have no clean way to see lessons, exams and school events in the calendar they already use (Google, Apple, Outlook, Home Assistant). An earlier private tool solves this for one family, but it is a single 693-line file with no tests. It also has a bug that can wipe subscribers' calendars, and it contains homelab-specific deploy code that makes it unsafe to publish.

## Users
- **Self-hosting parent** (primary): runs one Docker container at home or on a NAS/Raspberry Pi, with their own Librus parent account. Comfortable with copying a `.env` file, not with code.
- **Family member** (secondary): only subscribes to a feed link (partner, grandparent, the child), often wanting a filtered view such as exams only.
- **Contributor**: fixes the scraper when the portal changes; needs tests and fixtures to work without a real account.

## Goals
1. Publish a safe, self-host-only project that a non-technical parent can install with one command.
2. Feeds are correct and never wipe themselves when Librus fails.
3. More useful feeds: filters, exam reminders, homework, Polish and English.

## User stories and acceptance criteria
**US1: Install.** As a parent, I install with one documented `docker run` or compose command using a public image.
- AC1.1: a multi-arch image (amd64, arm64) is published to GHCR with semver tags.
- AC1.2: the README quick start works on a clean machine without cloning; the default port binds to 127.0.0.1.
- AC1.3: the app refuses to start without credentials and an access token unless dev mode is explicitly set.

**US2: Reliable feeds.** As a subscriber, my calendar never goes empty because Librus had a bad moment.
- AC2.1: on an upstream error the last good feed is served (stale), or a 503 if none exists; never an empty calendar.
- AC2.2: a 401 refreshes the API token before any password login. Password logins are throttled with backoff and a circuit breaker, so the parent's account is not locked.
- AC2.3: feeds pass an RFC 5545 validator (DTSTAMP, VTIMEZONE, unique UIDs, including parallel lessons) and import into Google, Apple and Outlook.
- AC2.4: no owner-specific domain in UIDs or PRODID; the UID domain is configurable.

**US3: Private links.** As a parent, I can share one child's feed without exposing the others.
- AC3.1: each feed has its own opaque, revocable link token (no single shared token for everything); constant-time compare; minimum length enforced.
- AC3.2: tokens and child names are not written to logs.
- AC3.3: bad or non-ASCII tokens give 401/404, never 500.

**US4: Filtered feeds and reminders.** As a parent, I give my child an "exams only" calendar with a reminder the evening before.
- AC4.1: feed URLs accept filters for event types, subjects and cancelled lessons (show or hide).
- AC4.2: an optional VALARM reminder per feed (default off; for example the day before at 18:00).

**US5: Homework.** As a parent, I see homework due dates in my calendar.
- AC5.1: a homework feed per child lists assignments as events on their due date, with subject and description.
- AC5.2: if the endpoint is unavailable (403 or a paid add-on), the feed returns a clear empty-state notice and the other feeds keep working.

**US6: Subscribe page.** As a non-technical parent, I open one page and add feeds with a click or a QR code.
- AC6.1: a read-only page lists children and feeds with webcal links, copyable https links and QR codes. It is protected by the admin token and holds no credential form.
- AC6.2: the page and feed labels are available in Polish and English (configurable, Polish by default).
- AC6.3: the subscribe page has a link builder form: pick a child and feed, then event types, subjects (names from Librus), cancelled lessons (hide, show, strike), an optional reminder (0-7 days before, at a time) and language. It shows the ready webcal and https links and a QR code for exactly those choices, using the same filter parameters as AC4.x. Invalid combinations are not offered; no hand-typed parameters are needed. It works without JavaScript and keeps the page's sign-in, CSP and no-store rules.

**US7: Trust.** As a visitor, I understand what the project is and the risks.
- AC7.1: GPL-3.0 LICENSE, a README disclaimer (unofficial, not affiliated with Librus, credentials stay on your machine, use at your own risk, conservative polling), SECURITY.md, CONTRIBUTING with fixture redaction rules, and a CHANGELOG.
- AC7.2: public CI runs lint, types, tests and scans on PRs, with no deploy and no self-hosted runner; actions are pinned by SHA.
- AC7.3: a gitleaks scan of the full history is clean; no homelab hostnames, paths, IPs, personal data or the owner's domain.

## Out of scope for v1.0
- A hosted service for other parents, a credential web form and message scraping (never).
- Grades and attendance as calendar feeds (better as notifications later).
- Notifications, Home Assistant sensors, CLI/PyPI and multiple parent accounts (v1.1 to v1.4 roadmap in `../architecture.md` §7).
- Live testing against real Librus accounts in CI (fixtures only).

## Constraints
- Self-host only. Minimum cache TTL is 30 minutes, enforced.
- The owner's existing private deployment will switch to the public image; it must keep its old UID_DOMAIN so subscribers get no duplicate events.
- Nothing is pushed or published without the owner's approval. The owner creates the public GitHub repo and flips visibility.
