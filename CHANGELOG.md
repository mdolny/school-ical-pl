# Changelog

## Unreleased

### Changed

- Event UIDs are now opaque hashes (`UID_SCHEME=v2`, the default): no child login or name in them,
  and lessons that share a slot stay distinct.

### Upgrading

- Set `UID_SCHEME=v1` to keep existing events. With `v2`, calendar apps replace every event once.
