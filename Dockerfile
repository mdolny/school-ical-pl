FROM python:3.12-slim

# Apply available Debian security fixes before installing application dependencies.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ src/
COPY app.py gunicorn.conf.py ./

# Create non-root user
RUN addgroup --system --gid 1001 appgroup && \
    adduser --system --uid 1001 --ingroup appgroup appuser

USER appuser

# The package lives in src/ (no pip install step: runtime dependencies come from requirements.txt).
ENV PYTHONPATH=/app/src

EXPOSE 8080

# One worker, because the cache is in its memory; four threads, so a slow Librus call does not block
# /health or cached feeds, and stale data is refreshed in the background.
CMD ["gunicorn", "-c", "gunicorn.conf.py", "-k", "gthread", "-w", "1", "--threads", "4", "-b", "0.0.0.0:8080", "--timeout", "120", "--preload", "app:app"]
