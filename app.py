import hmac
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from flask import Flask, Response, abort, jsonify, request
from icalendar import Calendar
from icalendar import Event as ICalEvent

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# --- Config ---
LIBRUS_EMAIL = os.environ["LIBRUS_EMAIL"]
LIBRUS_PASS = os.environ["LIBRUS_PASS"]
CACHE_TTL = int(os.getenv("CACHE_TTL_SECONDS", "1800"))
WEEKS_AHEAD = int(os.getenv("WEEKS_AHEAD", "4"))
TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Warsaw"))
ACCESS_TOKEN = os.environ.get("ACCESS_TOKEN", "")
REQUIRE_AUTH = os.getenv("REQUIRE_AUTH", "true").lower() in ("1", "true", "yes")
# Domain part of event UIDs and PRODID. Changing it later makes calendar apps
# treat every event as new, so keep it stable once feeds are subscribed.
UID_DOMAIN = os.getenv("UID_DOMAIN", "school-ical-pl.invalid")

if REQUIRE_AUTH and not ACCESS_TOKEN:
    log.critical(
        "ACCESS_TOKEN is not set but REQUIRE_AUTH is true. "
        "Set ACCESS_TOKEN or set REQUIRE_AUTH=false for local development."
    )
    sys.exit(1)

# --- Librus portal constants (from szkolny-eu reverse engineering) ---
PORTAL_AUTHORIZE = "https://portal.librus.pl/konto-librus/redirect/dru"
PORTAL_LOGIN = "https://portal.librus.pl/konto-librus/login/action"
PORTAL_TOKEN_URL = "https://portal.librus.pl/oauth2/access_token"
PORTAL_API = "https://portal.librus.pl/api"
API_BASE = "https://api.librus.pl/2.0"
CLIENT_ID = "VaItV6oRutdo8fnjJwysnTjVlvaswf52ZqmXsJGP"
REDIRECT_URI = "app://librus"
UA = "Mozilla/5.0 (Linux; Android 12; Build/RQ3A) LibrusMobileApp"

# --- Runtime state ---
_state = {
    "portal_token": None,
    "portal_refresh": None,
    "children": {},  # login -> {name, api_token, api_token_ts}
    "caches": {},  # login -> {ics, ts}
    "event_caches": {},  # login -> {ics, ts}
    "lookups": {},  # login -> {subjects, users, hw_categories, ts}
}


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------


def _portal_auth():
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": UA,
            "X-Requested-With": "pl.librus.librustv2",
        }
    )

    # 1. Load the OAuth authorization page → get CSRF + hidden form fields
    resp = session.get(PORTAL_AUTHORIZE, allow_redirects=True, timeout=30)
    soup = BeautifulSoup(resp.text, "html.parser")
    csrf_meta = soup.find("meta", {"name": "csrf-token"})
    csrf = csrf_meta["content"] if csrf_meta else None
    hidden = {
        inp["name"]: inp.get("value", "")
        for inp in soup.find_all("input", {"type": "hidden"})
        if inp.get("name")
    }

    # 2. POST credentials — disable auto-follow so we can catch the app:// redirect
    login_hdrs = {"Referer": PORTAL_AUTHORIZE}
    if csrf:
        login_hdrs["X-CSRF-TOKEN"] = csrf
    resp = session.post(
        PORTAL_LOGIN,
        data={"email": LIBRUS_EMAIL, "password": LIBRUS_PASS, **hidden},
        headers=login_hdrs,
        allow_redirects=False,
        timeout=30,
    )

    # 3. Manually follow HTTP/HTTPS redirects until we hit app://librus?code=...
    auth_code = None
    for _ in range(10):
        loc = resp.headers.get("Location", "")
        if not loc:
            break
        m = re.search(r"app://librus\?code=([^&\s]+)", loc)
        if m:
            auth_code = m.group(1)
            break
        if loc.startswith("http"):
            resp = session.get(loc, allow_redirects=False, timeout=30)
        else:
            break
    if not auth_code:
        raise RuntimeError(
            f"OAuth code not found in redirect chain. Last location: {resp.headers.get('Location', 'none')}"
        )

    # 4. Exchange code for access + refresh tokens
    token_resp = session.post(
        PORTAL_TOKEN_URL,
        data={
            "client_id": CLIENT_ID,
            "grant_type": "authorization_code",
            "code": auth_code,
            "redirect_uri": REDIRECT_URI,
        },
        timeout=30,
    )
    token_resp.raise_for_status()
    t = token_resp.json()
    _state["portal_token"] = t["access_token"]
    _state["portal_refresh"] = t["refresh_token"]
    log.info("Portal authentication successful")


def _portal_refresh():
    resp = requests.post(
        PORTAL_TOKEN_URL,
        data={
            "client_id": CLIENT_ID,
            "grant_type": "refresh_token",
            "refresh_token": _state["portal_refresh"],
        },
        headers={"User-Agent": UA},
        timeout=30,
    )
    resp.raise_for_status()
    t = resp.json()
    _state["portal_token"] = t["access_token"]
    _state["portal_refresh"] = t["refresh_token"]
    log.info("Portal token refreshed")


def _portal_get(path):
    def _get():
        return requests.get(
            PORTAL_API + path,
            headers={
                "User-Agent": UA,
                "Authorization": f"Bearer {_state['portal_token']}",
            },
            timeout=30,
        )

    resp = _get()
    if resp.status_code == 401:
        _portal_refresh()
        resp = _get()
    resp.raise_for_status()
    return resp.json()


def _api_get(api_token, endpoint):
    resp = requests.get(
        f"{API_BASE}/{endpoint}",
        headers={"User-Agent": UA, "Authorization": f"Bearer {api_token}"},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def _load_children():
    data = _portal_get("/v3/SynergiaAccounts")
    _state["children"] = {}
    for acct in data.get("accounts", []):
        login = acct["login"]
        _state["children"][login] = {
            "name": acct["studentName"],
            "api_token": None,
            "api_token_ts": 0.0,
        }
    names = [c["name"] for c in _state["children"].values()]
    log.info(f"Found {len(names)} child account(s): {names}")


def _get_api_token(login):
    child = _state["children"][login]
    if time.monotonic() - child["api_token_ts"] > 5 * 3600:  # refresh every 5h
        data = _portal_get(f"/v3/SynergiaAccounts/fresh/{login}")
        child["api_token"] = data["accessToken"]
        child["api_token_ts"] = time.monotonic()
        log.info(f"API token refreshed for {child['name']}")
    return child["api_token"]


def _ensure_ready():
    if not _state["portal_token"]:
        _portal_auth()
    if not _state["children"]:
        _load_children()


# ---------------------------------------------------------------------------
# Lookup tables (subjects, users, homework categories)
# ---------------------------------------------------------------------------

LOOKUP_TTL = 4 * 3600  # refresh lookups every 4 hours


def _get_lookups(login):
    api_token = _get_api_token(login)
    if login not in _state["lookups"]:
        _state["lookups"][login] = {
            "subjects": {},
            "users": {},
            "hw_categories": {},
            "ts": 0.0,
        }
    lk = _state["lookups"][login]
    if time.monotonic() - lk["ts"] > LOOKUP_TTL:
        try:
            subjects_data = _api_get(api_token, "Subjects")
            lk["subjects"] = {
                s["Id"]: s.get("Name", "?") for s in subjects_data.get("Subjects", [])
            }
            log.info(f"Loaded {len(lk['subjects'])} subjects for {login}")
        except Exception as e:
            log.warning(f"Failed to load Subjects for {login}: {e}", exc_info=True)

        try:
            users_data = _api_get(api_token, "Users")
            lk["users"] = {
                u["Id"]: f"{u.get('FirstName', '')} {u.get('LastName', '')}".strip()
                for u in users_data.get("Users", [])
            }
            log.info(f"Loaded {len(lk['users'])} users for {login}")
        except Exception as e:
            log.warning(f"Failed to load Users for {login}: {e}", exc_info=True)

        try:
            cat_data = _api_get(api_token, "HomeWorks/Categories")
            lk["hw_categories"] = {
                c["Id"]: c.get("Name", "?") for c in cat_data.get("Categories", [])
            }
            log.info(
                f"Loaded {len(lk['hw_categories'])} homework categories for {login}"
            )
        except Exception as e:
            log.warning(
                f"Failed to load HomeWorks/Categories for {login}: {e}", exc_info=True
            )

        lk["ts"] = time.monotonic()
    return lk


# ---------------------------------------------------------------------------
# Events calendar builder (exams, PT conferences, free days)
# ---------------------------------------------------------------------------


def _build_events_ics(login):
    api_token = _get_api_token(login)
    child_name = _state["children"][login]["name"]
    lookups = _get_lookups(login)

    cal = Calendar()
    cal.add("prodid", f"-//Librus Synergia Events//{child_name}//{UID_DOMAIN}//")
    cal.add("version", "2.0")
    cal.add("X-WR-CALNAME", f"Synergia Wydarzenia - {child_name}")
    cal.add("NAME", f"Synergia Wydarzenia - {child_name}")
    cal.add("X-WR-TIMEZONE", "Europe/Warsaw")
    cal.add("CALSCALE", "GREGORIAN")
    cal.add("METHOD", "PUBLISH")

    today = datetime.now(TZ).date()

    # --- 1. HomeWorks (exams, quizzes, projects, etc.) ---
    try:
        hw_data = _api_get(api_token, "HomeWorks")
        homeworks = hw_data.get("HomeWorks", [])
        log.info(f"Fetched {len(homeworks)} HomeWorks for {child_name}")
    except Exception as e:
        log.warning(f"HomeWorks fetch failed for {child_name}: {e}", exc_info=True)
        homeworks = []

    for hw in homeworks:
        hw_date_str = hw.get("Date", "")
        if not hw_date_str:
            continue
        try:
            hw_date = (
                datetime.strptime(hw_date_str, "%Y-%m-%d").replace(tzinfo=TZ).date()
            )
        except ValueError:
            continue
        # Only include events from 2 weeks ago up to WEEKS_AHEAD into the future
        if hw_date < today - timedelta(weeks=2) or hw_date > today + timedelta(
            weeks=WEEKS_AHEAD
        ):
            continue

        hw_id = hw.get("Id", 0)
        content = hw.get("Content", "").strip()
        cat_id = (hw.get("Category") or {}).get("Id")
        cat_name = lookups["hw_categories"].get(cat_id, "Wydarzenie")
        subj_id = (hw.get("Subject") or {}).get("Id")
        subj_name = lookups["subjects"].get(subj_id, "")
        teacher_id = (hw.get("CreatedBy") or {}).get("Id")
        teacher = lookups["users"].get(teacher_id, "")
        lesson_no = hw.get("LessonNo")
        time_from = hw.get("TimeFrom", "")

        # Build summary: [Category] Subject - Content
        summary_parts = [f"[{cat_name}]"]
        if subj_name:
            summary_parts.append(subj_name)
        if content:
            summary_parts.append(f"- {content}")
        summary = " ".join(summary_parts)

        ev = ICalEvent()
        ev.add("uid", f"librus-event-{login}-{hw_id}@{UID_DOMAIN}")
        ev.add("summary", summary)

        # If we have a specific time, create a timed event; otherwise all-day
        if time_from:
            try:
                dt_start = datetime.strptime(
                    f"{hw_date_str} {time_from}", "%Y-%m-%d %H:%M"
                ).replace(tzinfo=TZ)
                ev.add("dtstart", dt_start)
                ev.add("dtend", dt_start + timedelta(minutes=45))
            except ValueError:
                ev.add("dtstart", hw_date)
        else:
            ev.add("dtstart", hw_date)

        desc_parts = []
        if content:
            desc_parts.append(content)
        if teacher:
            desc_parts.append(f"Nauczyciel: {teacher}")
        if cat_name:
            desc_parts.append(f"Typ: {cat_name}")
        if lesson_no:
            desc_parts.append(f"Lekcja nr: {lesson_no}")
        if desc_parts:
            ev.add("description", "\n".join(desc_parts))

        cal.add_component(ev)

    # --- 2. ParentTeacherConferences ---
    try:
        ptc_data = _api_get(api_token, "ParentTeacherConferences")
        conferences = ptc_data.get("ParentTeacherConferences", [])
        log.info(
            f"Fetched {len(conferences)} ParentTeacherConferences for {child_name}"
        )
    except Exception as e:
        log.warning(
            f"ParentTeacherConferences fetch failed for {child_name}: {e}",
            exc_info=True,
        )
        conferences = []

    for ptc in conferences:
        ptc_date_str = ptc.get("Date", "")
        if not ptc_date_str:
            continue
        try:
            ptc_date = (
                datetime.strptime(ptc_date_str, "%Y-%m-%d").replace(tzinfo=TZ).date()
            )
        except ValueError:
            continue
        if ptc_date < today - timedelta(weeks=2) or ptc_date > today + timedelta(
            weeks=WEEKS_AHEAD
        ):
            continue

        ptc_id = ptc.get("Id", 0)
        topic = ptc.get("Topic", "Zebranie z rodzicami")
        ptc_time = ptc.get("Time", "")
        teacher_id = (ptc.get("Teacher") or {}).get("Id")
        teacher = lookups["users"].get(teacher_id, "")

        ev = ICalEvent()
        ev.add("uid", f"librus-ptc-{login}-{ptc_id}@{UID_DOMAIN}")
        ev.add("summary", f"[Zebranie] {topic}")

        if ptc_time and ptc_time != "00:00:00":
            try:
                time_str = ptc_time[:5]  # HH:MM from HH:MM:SS
                dt_start = datetime.strptime(
                    f"{ptc_date_str} {time_str}", "%Y-%m-%d %H:%M"
                ).replace(tzinfo=TZ)
                ev.add("dtstart", dt_start)
                ev.add("dtend", dt_start + timedelta(hours=1))
            except ValueError:
                ev.add("dtstart", ptc_date)
        else:
            ev.add("dtstart", ptc_date)

        desc_parts = [topic]
        if teacher:
            desc_parts.append(f"Nauczyciel: {teacher}")
        ev.add("description", "\n".join(desc_parts))
        cal.add_component(ev)

    # --- 3. SchoolFreeDays ---
    try:
        sfd_data = _api_get(api_token, "SchoolFreeDays")
        free_days = sfd_data.get("SchoolFreeDays", [])
        log.info(f"Fetched {len(free_days)} SchoolFreeDays for {child_name}")
    except Exception as e:
        log.warning(f"SchoolFreeDays fetch failed for {child_name}: {e}", exc_info=True)
        free_days = []

    for fd in free_days:
        fd_from_str = fd.get("DateFrom", "")
        fd_to_str = fd.get("DateTo", fd_from_str)
        fd_name = fd.get("Name", "Dzień wolny")
        fd_id = fd.get("Id", 0)
        if not fd_from_str:
            continue
        try:
            fd_from = (
                datetime.strptime(fd_from_str, "%Y-%m-%d").replace(tzinfo=TZ).date()
            )
            fd_to = datetime.strptime(fd_to_str, "%Y-%m-%d").replace(tzinfo=TZ).date()
        except ValueError:
            continue
        # Include free days that overlap with our date window
        window_start = today - timedelta(weeks=2)
        window_end = today + timedelta(weeks=WEEKS_AHEAD)
        if fd_to < window_start or fd_from > window_end:
            continue

        ev = ICalEvent()
        ev.add("uid", f"librus-freeday-{login}-{fd_id}@{UID_DOMAIN}")
        ev.add("summary", f"[Wolne] {fd_name}")
        ev.add("dtstart", fd_from)
        # iCal all-day events: DTEND is exclusive, so add 1 day
        ev.add("dtend", fd_to + timedelta(days=1))
        ev.add("description", fd_name)
        cal.add_component(ev)

    return cal.to_ical()


def _get_cached_events_ics(login):
    if login not in _state["event_caches"]:
        _state["event_caches"][login] = {"ics": None, "ts": 0.0}
    cache = _state["event_caches"][login]
    now = time.monotonic()
    if cache["ics"] is None or (now - cache["ts"]) > CACHE_TTL:
        cache["ics"] = _build_events_ics(login)
        cache["ts"] = now
        log.info(f"Events cache updated for {_state['children'][login]['name']}")
    return cache["ics"]


# ---------------------------------------------------------------------------
# iCal builder (timetable)
# ---------------------------------------------------------------------------


def _build_ics(login):
    api_token = _get_api_token(login)
    child_name = _state["children"][login]["name"]

    # Subject and teacher names are embedded directly in the timetable response
    cal = Calendar()
    cal.add("prodid", f"-//Librus Synergia//{child_name}//{UID_DOMAIN}//")
    cal.add("version", "2.0")
    cal.add("X-WR-CALNAME", f"Synergia - {child_name}")
    cal.add("NAME", f"Synergia - {child_name}")
    cal.add("X-WR-TIMEZONE", "Europe/Warsaw")
    cal.add("CALSCALE", "GREGORIAN")
    cal.add("METHOD", "PUBLISH")

    today = datetime.now(TZ).date()
    monday = today - timedelta(days=today.weekday())

    for week_offset in range(WEEKS_AHEAD):
        week_monday = monday + timedelta(weeks=week_offset)
        week_str = week_monday.strftime("%Y-%m-%d")
        try:
            timetable = _api_get(api_token, f"Timetables?weekStart={week_str}")[
                "Timetable"
            ]
        except Exception as e:
            log.warning(
                f"Timetable week+{week_offset} failed for {child_name}: {e}",
                exc_info=True,
            )
            continue

        for date_str, day_slots in timetable.items():
            for slot in day_slots:
                for lesson in slot:
                    if lesson.get("IsCanceled"):
                        continue
                    hour_from = lesson.get("HourFrom", "")
                    hour_to = lesson.get("HourTo", "")
                    if not hour_from or not hour_to:
                        continue

                    subj_name = (lesson.get("Subject") or {}).get("Name", "?")
                    teacher_obj = lesson.get("Teacher") or {}
                    teacher = f"{teacher_obj.get('FirstName', '')} {teacher_obj.get('LastName', '')}".strip()
                    lesson_no = lesson.get("LessonNo", 0)

                    ev = ICalEvent()
                    ev.add("uid", f"librus-{login}-{date_str}-{lesson_no}@{UID_DOMAIN}")
                    summary = (
                        f"[Zastępstwo] {subj_name}"
                        if lesson.get("IsSubstitutionClass")
                        else subj_name
                    )
                    ev.add("summary", summary)
                    ev.add(
                        "dtstart",
                        datetime.strptime(
                            f"{date_str} {hour_from}", "%Y-%m-%d %H:%M"
                        ).replace(tzinfo=TZ),
                    )
                    ev.add(
                        "dtend",
                        datetime.strptime(
                            f"{date_str} {hour_to}", "%Y-%m-%d %H:%M"
                        ).replace(tzinfo=TZ),
                    )
                    if teacher:
                        ev.add("description", teacher)
                    cal.add_component(ev)

    return cal.to_ical()


def _get_cached_ics(login):
    if login not in _state["caches"]:
        _state["caches"][login] = {"ics": None, "ts": 0.0}
    cache = _state["caches"][login]
    now = time.monotonic()
    if cache["ics"] is None or (now - cache["ts"]) > CACHE_TTL:
        cache["ics"] = _build_ics(login)
        cache["ts"] = now
        log.info(f"Cache updated for {_state['children'][login]['name']}")
    return cache["ics"]


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


@app.before_request
def _check_token():
    if not ACCESS_TOKEN:
        return  # token not configured, allow all (REQUIRE_AUTH=false only)
    if request.path == "/health":
        return  # health endpoint stays open for monitoring
    token = request.args.get("token", "")
    if not token or not hmac.compare_digest(token, ACCESS_TOKEN):
        abort(401)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/")
def index():
    try:
        _ensure_ready()
    except Exception:
        log.exception("Startup failed")
        return jsonify({"error": "Service temporarily unavailable"}), 503
    qs = f"?token={ACCESS_TOKEN}" if ACCESS_TOKEN else ""
    return jsonify(
        {
            "calendars": {
                login: {
                    "name": c["name"],
                    "timetable_url": f"/{login}/calendar.ics{qs}",
                    "events_url": f"/{login}/events.ics{qs}",
                }
                for login, c in _state["children"].items()
            }
        }
    )


@app.route("/<login>/calendar.ics")
def serve_ics(login):
    try:
        _ensure_ready()
    except Exception:
        log.exception("Auth error")
        return Response("Service temporarily unavailable", status=503)

    if login not in _state["children"]:
        return Response("Not found", status=404)

    try:
        ics = _get_cached_ics(login)
    except Exception:
        log.exception(f"Calendar build failed for {login}")
        try:  # re-auth once and retry
            _portal_auth()
            _state["caches"].pop(login, None)
            ics = _get_cached_ics(login)
        except Exception:
            log.exception(f"Calendar retry failed for {login}")
            stale = (_state["caches"].get(login) or {}).get("ics")
            if stale:
                log.warning(f"Serving stale cache for {login}")
                return Response(stale, mimetype="text/calendar; charset=utf-8")
            return Response("Service temporarily unavailable", status=503)

    return Response(
        ics,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{login}.ics"'},
    )


@app.route("/<login>/events.ics")
def serve_events_ics(login):
    try:
        _ensure_ready()
    except Exception:
        log.exception("Auth error")
        return Response("Service temporarily unavailable", status=503)

    if login not in _state["children"]:
        return Response("Not found", status=404)

    try:
        ics = _get_cached_events_ics(login)
    except Exception:
        log.exception(f"Events calendar build failed for {login}")
        try:  # re-auth once and retry
            _portal_auth()
            _state["event_caches"].pop(login, None)
            _state["lookups"].pop(login, None)
            ics = _get_cached_events_ics(login)
        except Exception:
            log.exception(f"Events retry failed for {login}")
            stale = (_state["event_caches"].get(login) or {}).get("ics")
            if stale:
                log.warning(f"Serving stale events cache for {login}")
                return Response(stale, mimetype="text/calendar; charset=utf-8")
            return Response("Service temporarily unavailable", status=503)

    return Response(
        ics,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{login}-events.ics"'},
    )


@app.route("/health")
def health():
    # Public health check — minimal info only.
    # Detailed diagnostics require a valid token.
    token = request.args.get("token", "")
    authenticated = ACCESS_TOKEN and hmac.compare_digest(token, ACCESS_TOKEN)

    if authenticated:
        return jsonify(
            {
                "status": "ok",
                "upstream_auth": _state["portal_token"] is not None,
                "children": {
                    login: {
                        "name": c["name"],
                        "timetable_cached": (_state["caches"].get(login) or {}).get(
                            "ics"
                        )
                        is not None,
                        "events_cached": (_state["event_caches"].get(login) or {}).get(
                            "ics"
                        )
                        is not None,
                    }
                    for login, c in _state["children"].items()
                },
            }
        )

    return jsonify({"status": "ok"})


if __name__ == "__main__":
    _portal_auth()
    _load_children()
    app.run(host="0.0.0.0", port=8080)  # nosec B104 — dev-only; production uses gunicorn
