"""Entry point kept for `gunicorn app:app` and the Dockerfile; the code lives in src/school_ical_pl/."""

from school_ical_pl.config import Settings, configure_logging
from school_ical_pl.web.app import create_app, warm_up

configure_logging()
app = create_app(Settings.from_env())

if __name__ == "__main__":
    warm_up(app)
    app.run(host="0.0.0.0", port=8080)  # nosec B104 — dev-only; production uses gunicorn
