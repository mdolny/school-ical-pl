# school-ical-pl: tasks (public v1.0)

Repo: local `~/code/school-ical-pl` (not on GitHub until the owner approves). One branch `feat/<topic>` per task; local commits only.
After each task: `reviewer` checks the diff; `qa` checks acceptance criteria at the batch end. Step numbers refer to `../architecture.md` §5.

| ID | Task | Owner | Depends on | Done when |
|---|---|---|---|---|
| T0 | Seed the fresh repo: one clean initial commit from the earlier private code. Remove the homelab deploy job, host labels, home paths and INCLUDE_ZRK leftovers. Make the owner domain an env var (no behaviour change otherwise). Generic README draft, GPL-3.0 LICENSE, public `ci.yml` (lint plus scans, PR-triggered, actions pinned by SHA, no self-hosted runner). Noreply author. | devops | none | gitleaks clean; Security confirms no homelab or personal details; the app still starts |
| T1 | Step 0-1: pyproject, pytest, characterization tests that snapshot today's ICS output with mocked endpoints, redacted fixtures plus a redaction test | qa | T0 | tests pass on unchanged code; fixtures contain no real data |
| T2 | Steps 2-3: move into `src/` package with an `app.py` shim; Settings and `create_app()` | backend | T1 | golden output unchanged; container healthcheck green |
| T3 | Step 4: typed models and parse; mypy --strict on the package | backend | T2 | golden output unchanged; mypy clean |
| T4 | Step 5: error hierarchy, token ladder, login throttling, circuit breaker, empty-feed guard (AC2.1, AC2.2) | backend | T3 | new tests: an upstream 500 gives stale or 503, never empty; 401 refreshes before login; no redirect Location or other portal URL with tokens in logs (security L3); the first request after start fetches a token even on a host up under 5 h (no "Bearer None", app.py:189/:226 vs time.monotonic()); stale feed still served when the retry login fails; T1 F1 xfails flip to pass |
| T5 | Step 6: cache module (per-endpoint TTL, stale-while-revalidate, single flight, 30 min minimum) | backend | T4 | cache tests with a fake clock; GET retry with backoff for timeouts and 5xx on idempotent requests only, honouring 429 Retry-After; `/health` reports cache age and breaker state with no secrets (spec §3.2, moved from T4 review) |
| T6 | Step 7: RFC fixes: DTSTAMP, VTIMEZONE, unique UIDs for parallel lessons, configurable UID domain (AC2.3, AC2.4) | backend | T5 | validator re-parse test; golden files updated; Content-Type has one charset (app.py:621,656); T1 F7 xfail flips to pass |
| T7 | Step 8 + security: per-feed opaque tokens, constant-time compare, non-ASCII safe, no PII in logs, ETag/304, `/feeds/<feed_id>`, legacy aliases (AC3.x, AC1.3) | backend | T6 | web tests; Security review; minimum token length enforced at startup; with REQUIRE_AUTH=false the app refuses a non-loopback bind (security M1, M2); a `PORTAL_CHANGED` log tag when the portal layout changes (spec §3.2, moved from T5 review) |
| T8 | Step 9: UID scheme v2 behind `UID_SCHEME`, documented in the changelog | backend | T7 | golden files for both schemes |
| T9 | Filters and VALARM reminders (AC4.x) | backend | T7 | filter and alarm tests |
| T10 | Homework feed (AC5.x) | backend | T8, T9 | fixture tests including the 403 / unavailable case |
| T11 | PL/EN labels for feeds (`i18n.py`) (AC6.2 feeds) | backend | T9 | tests for both languages |
| T12 | Subscribe page: webcal and https links, QR codes, PL/EN, admin token (AC6.1, AC6.2) | frontend | T7, T11 | page tests; screenshots desktop and mobile |
| T13 | Release pipeline: multi-arch GHCR image, semver tags, SBOM, Trivy pinned; compose binds 127.0.0.1 and builds or pulls the public image (AC1.1, AC1.2, AC7.2) | devops | T2 | dry-run workflow on a branch; local multi-arch build; base image pinned by digest and a hashed lockfile (security L5) |
| T14 | Docs: README (quick start, feeds, filters, HA Remote Calendar guide), disclaimer, SECURITY.md, CONTRIBUTING (fixture redaction), CHANGELOG (AC7.1) | architect | T12, T13 | Reviewer approves; quick start verified by QA on a clean environment |
| T15 | Owner's private deployment: switch to the public image with UID_DOMAIN kept at its old value; no self-hosted runner on the public repo | devops | T13 | dry-run plan reviewed; the owner applies it, including deleting the old deploy secrets and revoking the old SSH deploy key (security L6); set `FEED_TOKENS_MODE=shared` so existing subscriptions keep working; check the current ACCESS_TOKEN is at least 32 characters before switching (startup refuses shorter ones; a new token changes the subscription links) |
| T16 | Pre-public audit: full history and tree scan, CI permissions, final threat check | security | T0-T14 | no BLOCKER/HIGH open |
| T17 | v1.0 acceptance: all ACs on fixtures, ICS validator, import check in calendar clients where possible | qa | T0-T14 | pass table per AC |
| B1 | Backlog (after v1.0): optional `CACHE_DIR` persistence of the last good feeds across restarts (spec §3.3) | backend | T5 | a restart serves the last good feed from disk; files hold no tokens |
| GO | Create the GitHub repo, push, make the GHCR package public, tag v1.0.0; set Actions to require approval for all outside collaborators | owner | T16, T17 | owner approval |
