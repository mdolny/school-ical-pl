# school-ical-pl: runbook

Commands here are for the owner to run. Agents prepare them and do not run them.

## Release a version (GHCR image)

Workflow: `.github/workflows/release.yml`.

- **On a pull request** that touches the image (Dockerfile, `requirements.lock`, `src/`, …), and on a
  manual run, the `verify` job builds amd64 and arm64 on GitHub-hosted runners (arm64 runs natively),
  runs Trivy and starts the image offline until `/health` answers 200. It publishes nothing and has
  read-only permissions.
- **Only a pushed tag `vX.Y.Z`** (or `vX.Y.Z-rc.1`) publishes. A manual run, even when started on a
  tag, never publishes and never moves `latest` (the job and its first step both check the event).
  `verify` runs first. Then `publish` checks the tag format and that the tagged commit is on `main`,
  builds both platforms in one build and pushes them **by digest only** (no tag yet) with an SBOM and
  provenance. Trivy then scans that pushed digest for amd64 and arm64 and fails the job on fixable
  HIGH/CRITICAL findings. Only after both scans pass are the tags put on that same digest, so the bytes
  users pull are the bytes that were scanned. Only that job gets `packages: write`, through the
  built-in `GITHUB_TOKEN`. A failed scan leaves an untagged digest in GHCR; nobody pulls it by tag.
- **Tags pushed:** always `X.Y.Z`. The moving tags go only to the highest stable release in their line:
  `X.Y` if it is the highest `vX.Y.*`, `X` if it is the highest `vX.*` (never a bare `0` for 0.x), and
  `latest` if it is the highest `v*` overall. So with `v1.4.2` and `v2.0.0` out, a backport `v1.4.3`
  gets `1.4.3`, `1.4` and `1`, but not `latest`. A pre-release gets only `X.Y.Z-pre`.
- **Weekly (Monday):** the `scan-published` job pulls the published `latest` from GHCR for both
  platforms and runs Trivy on it, so new CVEs in what users run show up as a failed run. It skips with
  a notice until the first stable release exists. If it fails, cut a patch release (the rebuild picks
  up the Debian fixes) or bump the base image.

Steps (on an up-to-date `main`, after CI is green):

1. Bump the `SCHOOL_ICAL_PL_VERSION` default in `docker-compose.yml`
   (`${SCHOOL_ICAL_PL_VERSION:-X.Y.Z}`) and the version in the README "Install from GHCR" section;
   merge that through a PR.
2. Tag and push:

   ```bash
   git tag -a v1.0.0 -m "v1.0.0"
   git push origin v1.0.0
   ```

After the first release, once: the GHCR package starts **private**. Make it public in
Package settings → Change visibility, and check that the package page links to the repository.

## Check that it works

```bash
# 1. Both architectures are in the index:
docker buildx imagetools inspect ghcr.io/mdolny/school-ical-pl:1.0.0
# 2. SBOM and provenance are attached:
docker buildx imagetools inspect ghcr.io/mdolny/school-ical-pl:1.0.0 --format '{{ json .SBOM }}' | head -c 300; echo
docker buildx imagetools inspect ghcr.io/mdolny/school-ical-pl:1.0.0 --format '{{ json .Provenance }}' | head -c 300; echo
# 3. Anonymous pull works (log out of ghcr.io first) and the image starts offline:
docker logout ghcr.io
docker run -d --name sip-check --network none \
  -e LIBRUS_EMAIL=check@example.invalid -e LIBRUS_PASS=x \
  -e ACCESS_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  ghcr.io/mdolny/school-ical-pl:1.0.0
sleep 5
docker exec sip-check python -c "import urllib.request as u; print(u.urlopen('http://localhost:8080/health').status)"   # 200
docker rm -f sip-check
```

## Roll back

- **Users on compose:** set the previous version in `.env` (`SCHOOL_ICAL_PL_VERSION=0.9.0`), then
  `docker compose pull && docker compose up -d`.
- **A bad release:** do not move or delete the tag, since users may have pulled it. Fix forward
  with `vX.Y.(Z+1)`. Example: 1.0.1 is bad and 1.0.0 was good. To point `latest`, `1` and `1.0` back
  at 1.0.0 before the fix is out:

  ```bash
  docker buildx imagetools create -t ghcr.io/mdolny/school-ical-pl:latest \
    -t ghcr.io/mdolny/school-ical-pl:1 -t ghcr.io/mdolny/school-ical-pl:1.0 \
    ghcr.io/mdolny/school-ical-pl:1.0.0
  ```

  This needs `docker login ghcr.io` with a token that has `write:packages`. Say in the bad release's
  notes that it was withdrawn.

## Base image and lockfile updates

- **Base image:** `Dockerfile` pins `python:3.12-slim` by digest. Dependabot opens a weekly PR with
  the new digest; the `verify` job on that PR builds and scans it. To bump by hand:
  `docker buildx imagetools inspect python:3.12-slim` and copy the top-level `Digest`.
  The runtime stage still runs `apt-get upgrade`: on 2026-12-16 the pinned base had 11 fixable
  Debian HIGH findings that only the upgrade removed, and the release scan fails on those.
- **Python dependencies:** `requirements.txt` (runtime pins) and `[dependency-groups] dev` in
  `pyproject.toml` are the inputs. `scripts/lock.sh` (needs `uv`) writes:
  - `requirements.lock`: runtime only, with hashes. The image installs it with
    `pip install --require-hashes --no-deps --only-binary=:all:`, and pip-audit audits it.
  - `requirements-dev.lock`: runtime + dev, with hashes, constrained to the runtime versions. CI installs it.

  ```bash
  scripts/lock.sh             # after editing requirements.txt or the dev group
  scripts/lock.sh --upgrade   # also move transitive dependencies to their newest versions
  python3 scripts/check_lock.py
  ```

  Dependabot's pip PRs change only the pins; CI (`check_lock.py` in the lint job) fails until
  `scripts/lock.sh` is run on that branch and the lockfiles are committed.

## GitHub settings for the owner (after the repo exists)

- Settings → Actions → General: require approval for workflows from all outside collaborators;
  allow only GitHub-owned and selected actions (`docker/*`, `aquasecurity/trivy-action`,
  `aquasecurity/setup-trivy`; the last one is used inside `trivy-action`, which pins it by SHA:
  v0.2.6, `3fb12ec12f41e471780db15c232d5dd185dcb514`); turn on "Require actions to be pinned to a
  full-length commit SHA".
- Rulesets: protect `main` (CI checks required) and protect tags `v*` (only the owner may create
  them, no updates or deletion), so only a reviewed commit can be published.

## Later (accepted for now, not done)

- **Publish the verified bytes:** let `verify` push by digest per platform and have `publish` join
  them with `docker buildx imagetools create`, instead of building again in `publish`. Today the
  pushed digest is scanned before tagging, but it is a second build of the verified commit.
- **Tool pins:** ruff, pip-audit and Trivy are pinned by version in the workflows; move ruff and
  pip-audit into `requirements-dev.lock` (with hashes) and pin Trivy by checksum.
- **Signed attestations:** SBOM and provenance are attached but unsigned; add
  `actions/attest-build-provenance` (needs `id-token: write` and `attestations: write` in `publish`).
