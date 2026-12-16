"""Entry point kept for `gunicorn app:app` and the Dockerfile; the code lives in src/school_ical_pl/."""

from school_ical_pl.config import Settings, configure_logging
from school_ical_pl.web.app import create_app, warm_up
from school_ical_pl.web.bind import dev_server_host

configure_logging()
settings = Settings.from_env()
app = create_app(settings)

if __name__ == "__main__":
    warm_up(app)
    # dev only; production uses gunicorn, checked by gunicorn.conf.py
    app.run(host=dev_server_host(settings.require_auth), port=8080)
