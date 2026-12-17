# syntax=docker/dockerfile:1
# Base image: python:3.12-slim pinned by its multi-arch index digest, written out on both FROM
# lines (Dependabot updates FROM lines, not ARG defaults). Keep the two digests identical.
# See docs/runbook.md "Base image and lockfile updates".

# --- Build stage: install the locked, hash-checked dependencies into a virtualenv ---
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS deps

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN python -m venv /opt/venv
COPY requirements.lock .
# Wheels only, every file checked against its hash (requirements.lock, made by scripts/lock.sh).
RUN /opt/venv/bin/pip install --require-hashes --no-deps --only-binary=:all: -r requirements.lock

# --- Runtime stage ---
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Debian security fixes that the pinned base does not have yet. The official image is rebuilt
# less often than Debian ships fixes, and the release scan fails on fixable HIGH/CRITICAL, so this
# stays even though it makes the OS layer depend on the build date.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && \
    rm -rf /var/lib/apt/lists/*

# Non-root user
RUN addgroup --system --gid 1001 appgroup && \
    adduser --system --uid 1001 --ingroup appgroup appuser

COPY --from=deps /opt/venv /opt/venv

WORKDIR /app
# The package lives in src/ (no pip install step: runtime dependencies come from requirements.lock).
COPY src/ src/
COPY app.py gunicorn.conf.py ./

USER 1001:1001

EXPOSE 8080

# Same check as docker-compose.yml. Docker uses it; podman keeps it only with --format docker.
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')"]

# One worker, because the cache is in its memory; four threads, so a slow Librus call does not block
# /health or cached feeds, and stale data is refreshed in the background.
CMD ["gunicorn", "-c", "gunicorn.conf.py", "-k", "gthread", "-w", "1", "--threads", "4", "-b", "0.0.0.0:8080", "--timeout", "120", "--preload", "app:app"]
