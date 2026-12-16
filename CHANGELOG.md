# Changelog

## Unreleased

### Added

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
