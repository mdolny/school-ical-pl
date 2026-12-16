#!/usr/bin/env bash
# Regenerate the hashed lockfiles from requirements.txt and the dev group in pyproject.toml.
# Run from the repository root after changing either file:  scripts/lock.sh
# Add --upgrade to move transitive dependencies to their newest allowed versions.
set -euo pipefail
cd "$(dirname "$0")/.."
common=(--generate-hashes --universal --python-version 3.12 --quiet
        --custom-compile-command "scripts/lock.sh")
# Runtime only: installed by the Docker image and audited by pip-audit.
uv pip compile requirements.txt "${common[@]}" "$@" -o requirements.lock
# Runtime + dev tools (pytest, mypy): installed by CI. Constrained to the runtime versions above.
uv pip compile requirements.txt --group pyproject.toml:dev -c requirements.lock \
  "${common[@]}" "$@" -o requirements-dev.lock
