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
  built-in `GITHUB_TOKEN`.
- **If a release run fails:**
  - **Before the push** (verify, tag check, build): fix the cause, then re-run the failed jobs from
    the Actions page. If a code change is needed, release the next patch `vX.Y.(Z+1)` instead; do not
    move the tag.
  - **Scan failed** (fixable HIGH/CRITICAL on the pushed digest): re-run later if Debian has just
    published the fix (the rebuild picks it up), otherwise bump the base image or dependency and
    release the next patch. The scanned digest stays in GHCR as an untagged version, and once the
    package is public anyone can pull it by digest, so the owner deletes it: package page → all
    versions → the untagged version whose name is the digest from the failed run's Trivy step →
    Delete, plus its untagged platform and attestation versions pushed at the same minute. Never
    delete untagged versions in bulk: every good release's per-platform images also show as untagged.
    By command (needs a token with `delete:packages`):

    ```bash
    gh api /user/packages/container/school-ical-pl/versions \
      --jq '.[] | select(.metadata.container.tags | length == 0) | [.id, .name, .created_at] | @tsv'
    gh api -X DELETE /user/packages/container/school-ical-pl/versions/<id>
    ```

  - **A wrong or mistyped high tag** (for example `v10.0.0` instead of `v1.0.0`): as long as it
    exists, even if its own run failed, it is the highest `v*`, so no real release gets `latest`.
    The owner deletes that git tag (the `v*` ruleset blocks deletion, so use the owner's bypass) and
    any image it published, then re-runs or re-releases the real version:

    ```bash
    git push origin :refs/tags/v10.0.0 && git tag -d v10.0.0
    ```

- **Tags pushed:** always `X.Y.Z`. The moving tags go only to the highest stable release in their line:
  `X.Y` if it is the highest `vX.Y.*`, `X` if it is the highest `vX.*` (never a bare `0` for 0.x), and
  `latest` if it is the highest `v*` overall. So with `v1.4.2` and `v2.0.0` out, a backport `v1.4.3`
  gets `1.4.3`, `1.4` and `1`, but not `latest`. A pre-release gets only `X.Y.Z-pre`.
- **Weekly (Monday):** the `scan-published` job pulls the published `latest` from GHCR for both
  platforms and runs Trivy on it, so new CVEs in what users run show up as a failed run. It skips with
  a notice until the first stable release exists. If it fails, cut a patch release (the rebuild picks
  up the Debian fixes) or bump the base image.

Steps (on an up-to-date `main`, after CI is green):

1. On a `feat/release-X.Y.Z` branch, through a PR:
   - `version` in `pyproject.toml` and `__version__` in `src/school_ical_pl/__init__.py` (a test
     checks they match; it goes into the calendar `PRODID`);
   - the `PRODID` line in the `tests/golden/*.ics` files, and nothing else in them:
     `sed -i.bak 's#school-ical-pl//OLD//#school-ical-pl//X.Y.Z//#' tests/golden/*.ics && rm tests/golden/*.bak`,
     then `git diff --numstat tests/golden` shows `1 1` per file;
   - `CHANGELOG.md`: rename `Unreleased` to `X.Y.Z - YYYY-MM-DD` and add an empty `Unreleased`;
   - the `SCHOOL_ICAL_PL_VERSION` default in `docker-compose.yml` (`${SCHOOL_ICAL_PL_VERSION:-X.Y.Z}`)
     and in the README: the `vX.Y.Z` in the two `curl` URLs of the quick start (`docker-compose.yml`
     and `.env.sample`), the default version in "Image versions", the `SCHOOL_ICAL_PL_VERSION=`
     example and the image tag; find them with `grep -rn '<old version>' --exclude-dir=.git .`,
     which should then show only `CHANGELOG.md` and examples in this runbook.

   Merge it (squash), then tag the merged commit on `main`, not the branch commit: the squash makes
   a new commit, and `publish` refuses a tag whose commit is not on `main`.
2. Update `main`, check it is the merged commit, then tag and push:

   ```bash
   git switch main && git pull --ff-only
   git log --oneline -1    # the squashed "release: X.Y.Z" commit
   V=1.1.0   # the version being released
   git tag -a "v$V" -m "v$V"
   git push origin "v$V"
   ```

After the first release, once: the GHCR package starts **private**. Make it public in
Package settings → Change visibility, and check that the package page links to the repository.

## Check that it works

```bash
V=1.1.0   # the version just released
# 1. Both architectures are in the index:
docker buildx imagetools inspect "ghcr.io/mdolny/school-ical-pl:$V"
# 2. SBOM and provenance are attached:
docker buildx imagetools inspect "ghcr.io/mdolny/school-ical-pl:$V" --format '{{ json .SBOM }}' | head -c 300; echo
docker buildx imagetools inspect "ghcr.io/mdolny/school-ical-pl:$V" --format '{{ json .Provenance }}' | head -c 300; echo
# 3. Anonymous pull works (log out of ghcr.io first) and the image starts offline:
docker logout ghcr.io
docker run -d --name sip-check --network none \
  -e LIBRUS_EMAIL=check@example.invalid -e LIBRUS_PASS=x \
  -e ACCESS_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  "ghcr.io/mdolny/school-ical-pl:$V"
sleep 5
docker exec sip-check python -c "import urllib.request as u; print(u.urlopen('http://localhost:8080/health').status)"   # 200
docker rm -f sip-check
```

For a migration that preserves subscription links, save a nonempty sample from every legacy
feed before stopping the old service. Start the new stack with `docker compose up -d --wait`.
If startup fails, take the new stack down and start the stopped old stack immediately.
After either switch, check that every saved URL returns HTTP 200 and retains its event UIDs.
A successful `/health` request alone cannot verify subscriptions.

## Roll back

- **Users on compose:** set the previous version in `.env` (for example
  `SCHOOL_ICAL_PL_VERSION=1.0.0`), then `docker compose pull && docker compose up -d`.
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
- **Split `publish` by permission:** `build` (`packages: write`, push by digest) → `scan`
  (`packages: read`, Trivy on the digest) → `tag` (`packages: write`, `imagetools create`), so the
  scanner never runs with a write token.
- **Clean up on failure:** when the scan fails, delete the untagged versions that run pushed
  (`actions/delete-package-versions`, limited to that run's digests), instead of the manual step above.
- **Smoke test the pushed digest:** start `${IMAGE}@<digest>` offline on both platforms and require
  `/health` 200 before tagging, as `verify` does for its local build.
