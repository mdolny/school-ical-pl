# Changelog

## Unreleased

### Added

- Subscribe page at `/subscribe`: each child's feeds as `webcal://` and `http(s)://` links and QR
  codes, in Polish or English (`?lang=`). Sign in with `ACCESS_TOKEN`, in the form or as
  `Authorization: Bearer`. With `FEED_TOKENS_MODE=shared` the links hold `ACCESS_TOKEN`.
- `PUBLIC_URL`: the address the subscribe page builds its links from.
- English feed labels: `lang=en` on a feed URL, or `FEED_LANG=en` as the default. Polish stays the
  default and its output is unchanged. Names that Librus sends are not translated.
- Homework feed, `/feeds/<feed_id>/homework.ics`: assignments on their due date. When Librus does
  not offer the list (403/404) it holds one notice instead. Subjects are found through the lesson
  list. `HomeWorkAssignments`, `Lessons` and `Subjects` were verified live on one account
  (2026-12-17, response shape only); only one distinct lesson was seen.
  In `per-feed` mode `/` shows its own link.
- Feed filters in the query string: `types`, `subjects`, `cancelled=show|hide|strike`, and an
  opt-in `reminder` (for example `1d@18:00`). Unfiltered feeds are unchanged.

### Changed

- Event UIDs are now hashes (`UID_SCHEME=v2`, the default): the child's login is not readable in
  them, although it is a hashed input that can be guessed. UIDs are not secret. Lessons that share a
  slot stay distinct.

### Upgrading

- To keep existing events, set `UID_SCHEME=v1` and keep the same `UID_DOMAIN`. With `v2`, calendar
  apps replace every event once.
- With `v2`, changing `LIBRUS_EMAIL` re-creates every event, and a substitute teacher in a parallel
  lesson changes that lesson's UID.
