"""Tabi: a shared trip planner. Itinerary, places to see, bookings, and costs split between travellers.

Runs next to Yotei on the same server, reachable over Tailscale. The owner logs in with the password in .env;
travel mates join a trip with an invite link and get their own login. Each trip is only visible to its members.
A trip can show the owner's savings goal from Yotei (only to the owner).
"""
import io
import json
import os
import secrets
import time
import urllib.parse
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv
from flask import Flask, g, jsonify, redirect, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env"))

import db  # noqa: E402
import suite_sso  # noqa: E402

LONDON = ZoneInfo("Europe/London")
FRONTEND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")
CURRENCIES = ["GBP", "EUR", "USD", "CNY", "JPY", "HKD", "KRW", "AUD", "NZD", "CAD", "THB", "SGD"]
SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$", "CNY": "¥", "JPY": "¥", "HKD": "HK$", "KRW": "₩", "AUD": "A$",
           "NZD": "NZ$", "CAD": "C$", "THB": "฿", "SGD": "S$"}
PLACE_KINDS = {"sight", "food", "activity", "stay", "other"}
BOOKING_KINDS = {"flight", "train", "stay", "ticket", "visa", "insurance", "other"}
EXPENSE_CATS = {"travel", "stay", "food", "activities", "shopping", "other"}

app = Flask(__name__, static_folder=FRONTEND, static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
app.teardown_appcontext(db.close_db)
db.init_db()

import mimetypes  # noqa: E402
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/manifest+json", ".webmanifest")


def _secret_key():
    conn = db.connect()
    row = conn.execute("SELECT value FROM settings WHERE key = 'secret_key'").fetchone()
    key = row[0] if row else secrets.token_hex(32)
    if not row:
        conn.execute("INSERT INTO settings (key, value) VALUES ('secret_key', ?)", (key,))
        conn.commit()
    conn.close()
    return key


app.secret_key = _secret_key()
app.permanent_session_lifetime = timedelta(days=365)
# Each app on the server keeps its login in its own cookie: cookies ignore the port, so with the default
# name ("session") logging into one app logged you out of the others.
app.config["SESSION_COOKIE_NAME"] = "tabi_session"


def now_local():
    return datetime.now(LONDON).replace(tzinfo=None)


def body():
    return request.get_json(silent=True) or {}


def bad(msg, code=400):
    return jsonify({"error": msg}), code


def me():
    return g.uid


def setting(key, default=""):
    row = db.get_db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row and row[0] is not None else default


def set_setting(key, value):
    db.get_db().execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, value))


def text(data, key, limit, required=False):
    v = (data.get(key) or "").strip()[:limit]
    if required and not v:
        raise ValueError(f"{key.replace('_', ' ')} is required")
    return v or None


def a_date(v, required=False):
    if v in (None, ""):
        if required:
            raise ValueError("a date is required")
        return None
    try:
        return date.fromisoformat(str(v)).isoformat()
    except ValueError:
        raise ValueError("dates are YYYY-MM-DD")


def a_time(v):
    if v in (None, ""):
        return None
    v = str(v)
    if len(v) != 5 or v[2] != ":" or not (v[:2] + v[3:]).isdigit() or int(v[:2]) > 23 or int(v[3:]) > 59:
        raise ValueError("times are HH:MM")
    return v


def a_datetime(v):
    if v in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(v)[:16]).strftime("%Y-%m-%dT%H:%M")
    except ValueError:
        raise ValueError("date and time are YYYY-MM-DDTHH:MM")


def a_num(v, lo=-1e9, hi=1e9):
    if v in (None, ""):
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError("numbers only, please")
    if not lo <= v <= hi:
        raise ValueError("that number is out of range")
    return v


# ---------- Logging in (same as Kintore) ----------

PUBLIC_API = {"/api/login", "/api/health", "/api/join", "/api/invite-check"}
# The trip calendar link has its own private key in the address, so phones' calendar apps can read it.
PUBLIC_PREFIXES = ("/cal/",)


def _owner_password():
    return os.getenv("TABI_PASSWORD", "")


@app.before_request
def require_login():
    uid = session.get("uid")
    if uid == 1 and suite_sso.revoked(session):
        session.clear()  # "Sign out everywhere" was used
        uid = None
    if not uid and _owner_password() and suite_sso.owner_signed_in(request):  # already signed in to another of your apps
        session.permanent = True
        uid = session["uid"] = 1
        suite_sso.stamp(session)
    if not _owner_password() and not uid:
        uid = 1  # no password set (trying it on a PC)
    if uid:
        row = db.get_db().execute("SELECT id, is_admin FROM users WHERE id = ?", (uid,)).fetchone()
        if row:
            g.uid, g.admin = row["id"], bool(row["is_admin"])
            return None
        session.clear()
    path = request.path
    if path.startswith(PUBLIC_PREFIXES):
        return None
    if path.startswith("/api/") and path not in PUBLIC_API:
        return jsonify({"error": "Please log in"}), 401
    if path in ("/", "/index.html"):
        return redirect("/login")
    return None


@app.get("/login")
def login_page():
    if session.get("uid") or (_owner_password() and suite_sso.owner_signed_in(request)):
        return redirect("/")
    return app.send_static_file("login.html")


@app.get("/join")
def join_page():
    return app.send_static_file("join.html")


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/health")
def health():
    return jsonify({"ok": True})


@app.post("/api/login")
def login():
    data = body()
    username = (data.get("username") or "").strip()
    password = str(data.get("password") or "")
    conn = db.get_db()
    owner = conn.execute("SELECT * FROM users WHERE id = 1").fetchone()
    uid = None
    if (not username or username.lower() == owner["username"].lower()) and _owner_password() \
            and secrets.compare_digest(password, _owner_password()):
        uid = 1
    elif username:
        row = conn.execute("SELECT * FROM users WHERE username = ? AND id != 1", (username,)).fetchone()
        if row and row["password_hash"] and check_password_hash(row["password_hash"], password):
            uid = row["id"]
    if not uid:
        time.sleep(0.6)
        return bad("That name and password didn't match.", 401)
    session.clear()
    session.permanent = True
    session["uid"] = uid
    if uid == 1:  # you: sign in to the other apps too
        suite_sso.stamp(session)
        return suite_sso.set_cookie(jsonify({"ok": True}))
    return jsonify({"ok": True})


@app.post("/api/logout")
def logout():
    was_owner = session.get("uid") == 1
    session.clear()
    resp = jsonify({"ok": True})
    return suite_sso.clear_cookie(resp) if was_owner else resp


def _user(conn, uid):
    r = conn.execute("SELECT id, username, display_name, is_admin FROM users WHERE id = ?", (uid,)).fetchone()
    return dict(r) if r else None


SEKAI_FRIENDS = os.environ.get("SEKAI_FRIENDS", "/opt/sekai/friends")


def sekai_link(conn, u):
    """Where this person's own Sekai lives, for the switch button. Their own link from Settings wins;
    otherwise the owner gets the main Sekai and a friend gets the copy made with `sekai-friend add <name>`
    under their username or first name."""
    own = user_setting(u["id"], "sekai_url")
    if own:
        return own
    host = request.host.rsplit(":", 1)[0] if not request.host.startswith("[") else request.host.split("]")[0] + "]"
    if u["id"] == 1:
        return f"{'https' if host.endswith('.ts.net') else 'http'}://{host}/"  # your Sekai: https on the Tailscale name
    first = (u.get("display_name") or "").split(" ")[0].lower()
    for name in dict.fromkeys(n for n in (u["username"], first) if n):
        try:
            with open(os.path.join(SEKAI_FRIENDS, f"{name}.env")) as f:
                env = dict(line.strip().split("=", 1) for line in f if "=" in line)
        except (OSError, ValueError):
            continue
        if env.get("APP_ORIGIN", "").startswith("https://"):
            return env["APP_ORIGIN"] + "/"
    return ""


@app.get("/api/me")
def get_me():
    conn = db.get_db()
    u = _user(conn, me())
    u["sekai_own"] = user_setting(me(), "sekai_url")
    u["sekai_url"] = sekai_link(conn, u)
    return jsonify(u)


USERNAME_OK = set("abcdefghijklmnopqrstuvwxyz0123456789_.-")


def _check_username(conn, name, uid=None):
    name = (name or "").strip().lower()
    if not (2 <= len(name) <= 24) or set(name) - USERNAME_OK:
        raise ValueError("Usernames are 2-24 letters, numbers, dots, dashes or underscores.")
    clash = conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()
    if clash and clash[0] != uid:
        raise ValueError("That username is taken.")
    return name


def _check_display(name):
    name = (name or "").strip()
    if not 1 <= len(name) <= 30:
        raise ValueError("Pick a name (30 characters at most).")
    return name


@app.put("/api/me")
def edit_me():
    data = body()
    conn = db.get_db()
    try:
        if "username" in data:
            conn.execute("UPDATE users SET username = ? WHERE id = ?", (_check_username(conn, data["username"], me()), me()))
        if "display_name" in data:
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (_check_display(data["display_name"]), me()))
        if "sekai_url" in data:
            link = (data["sekai_url"] or "").strip()
            if link and (len(link) > 200 or not link.startswith(("http://", "https://"))):
                raise ValueError("Your Sekai link starts with http:// or https://.")
            conn.execute("INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?) ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value",
                         (me(), "sekai_url", link))
        if data.get("password"):
            if me() == 1:
                raise ValueError("Your password is the one in the server's .env file (shared with Yotei).")
            if len(data["password"]) < 8:
                raise ValueError("Passwords need at least 8 characters.")
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(data["password"]), me()))
    except ValueError as e:
        conn.rollback()
        return bad(str(e))
    conn.commit()
    return get_me()


def _valid_invite(conn, code):
    return conn.execute("SELECT * FROM invites WHERE code = ? AND used_by IS NULL AND expires_at > ?",
                        (code or "", now_local().isoformat(timespec="minutes"))).fetchone()


@app.get("/api/invite-check")
def invite_check():
    conn = db.get_db()
    inv = _valid_invite(conn, request.args.get("code"))
    trip = conn.execute("SELECT name FROM trips WHERE id = ?", (inv["trip_id"],)).fetchone() if inv else None
    return jsonify({"ok": bool(inv), "trip": trip["name"] if trip else None})


@app.post("/api/join")
def join():
    data = body()
    conn = db.get_db()
    inv = _valid_invite(conn, data.get("code"))
    if not inv:
        time.sleep(0.6)
        return bad("This invite link has expired or been used. Ask for a new one.")
    try:
        username = _check_username(conn, data.get("username"))
        display = _check_display(data.get("display_name"))
        if len(str(data.get("password") or "")) < 8:
            raise ValueError("Passwords need at least 8 characters.")
    except ValueError as e:
        return bad(str(e))
    uid = conn.execute("INSERT INTO users (username, display_name, password_hash, created_at) VALUES (?, ?, ?, ?)",
                       (username, display, generate_password_hash(data["password"]), now_local().isoformat(timespec="minutes"))).lastrowid
    if inv["trip_id"]:
        conn.execute("INSERT OR IGNORE INTO members (trip_id, user_id) VALUES (?, ?)", (inv["trip_id"], uid))
    conn.execute("UPDATE invites SET used_by = ? WHERE code = ?", (uid, inv["code"]))
    conn.commit()
    session.clear()
    session.permanent = True
    session["uid"] = uid
    return jsonify({"ok": True}), 201


# ---------- Trips ----------

def member_of(trip_id):
    """The trip row, if I'm on it."""
    return db.get_db().execute(
        "SELECT t.* FROM trips t JOIN members m ON m.trip_id = t.id WHERE t.id = ? AND m.user_id = ?", (trip_id, me())).fetchone()


def need_trip(trip_id):
    t = member_of(trip_id)
    if not t:
        raise LookupError
    return t


@app.errorhandler(LookupError)
def not_found(_e):
    return bad("Not found, or not your trip.", 404)


@app.errorhandler(ValueError)
def invalid(e):
    return bad(str(e))


def _members(conn, trip_id):
    return db.rows(conn.execute(
        "SELECT u.id, u.display_name, u.username FROM members m JOIN users u ON u.id = m.user_id WHERE m.trip_id = ? ORDER BY u.id",
        (trip_id,)))


def _trip_out(conn, t):
    t = dict(t)
    t.pop("cal_token", None)
    t["members"] = _members(conn, t["id"])
    t["symbol"] = SYMBOLS.get(t["local_currency"], t["local_currency"])
    t["home_symbol"] = SYMBOLS.get(t["home_currency"], t["home_currency"])
    if t["start_date"] and t["end_date"]:
        s, e = date.fromisoformat(t["start_date"]), date.fromisoformat(t["end_date"])
        t["nights"] = (e - s).days
        t["days_to_go"] = (s - now_local().date()).days
    t["counts"] = {k: conn.execute(f"SELECT COUNT(*) FROM {k} WHERE trip_id = ?", (t["id"],)).fetchone()[0]
                   for k in ("places", "bookings", "expenses", "todos")}
    t["todos_left"] = conn.execute("SELECT COUNT(*) FROM todos WHERE trip_id = ? AND done = 0", (t["id"],)).fetchone()[0]
    t["shared"] = len(t["members"]) > 1
    if t["link_savings"] and me() != 1:
        t["link_savings"] = 0  # the savings goal is the owner's own business
    return t


@app.get("/api/trips")
def list_trips():
    conn = db.get_db()
    trips = conn.execute("SELECT t.* FROM trips t JOIN members m ON m.trip_id = t.id WHERE m.user_id = ? "
                         "ORDER BY COALESCE(t.start_date, '9999'), t.id", (me(),)).fetchall()
    return jsonify([_trip_out(conn, t) for t in trips])


def _trip_fields(data, partial=False):
    out = {}
    if "name" in data or not partial:
        out["name"] = text(data, "name", 60, required=True)
    for k in ("start_date", "end_date"):
        if k in data:
            out[k] = a_date(data.get(k))
    if out.get("start_date") and out.get("end_date") and out["end_date"] < out["start_date"]:
        raise ValueError("The trip ends before it starts.")
    for k in ("home_currency", "local_currency"):
        if k in data:
            v = (data.get(k) or "").upper()
            if v not in CURRENCIES:
                raise ValueError(f"Currencies: {', '.join(CURRENCIES)}")
            out[k] = v
    if "fx_manual" in data:
        out["fx_manual"] = a_num(data.get("fx_manual"), 0.0001, 1e6)
    if "notes" in data:
        out["notes"] = text(data, "notes", 2000)
    if "emoji" in data:
        out["emoji"] = (data.get("emoji") or "").strip()[:8] or None
    if "link_savings" in data:
        out["link_savings"] = 1 if data.get("link_savings") and me() == 1 else 0
    if "daily_budget" in data:
        out["daily_budget"] = a_num(data.get("daily_budget"), 0, 1e7)
    return out


@app.post("/api/trips")
def add_trip():
    f = _trip_fields(body())
    conn = db.get_db()
    f.setdefault("home_currency", "GBP")
    f.setdefault("local_currency", f["home_currency"])
    f["created_by"], f["created_at"] = me(), now_local().isoformat(timespec="minutes")
    tid = conn.execute(f"INSERT INTO trips ({', '.join(f)}) VALUES ({', '.join('?' * len(f))})", tuple(f.values())).lastrowid
    conn.execute("INSERT INTO members (trip_id, user_id) VALUES (?, ?)", (tid, me()))
    conn.commit()
    tell_yotei(conn.execute("SELECT * FROM trips WHERE id = ?", (tid,)).fetchone())
    return jsonify(_trip_out(conn, member_of(tid))), 201


@app.put("/api/trips/<int:tid>")
def edit_trip(tid):
    need_trip(tid)
    f = _trip_fields(body(), partial=True)
    conn = db.get_db()
    if f:
        conn.execute(f"UPDATE trips SET {', '.join(f'{k} = ?' for k in f)} WHERE id = ?", (*f.values(), tid))
        t = conn.execute("SELECT * FROM trips WHERE id = ?", (tid,)).fetchone()
        if t["start_date"] and t["end_date"] and t["end_date"] < t["start_date"]:
            conn.rollback()
            return bad("The trip ends before it starts.")
        conn.commit()
        if {"name", "start_date", "end_date"} & set(f):
            tell_yotei(t)
    return jsonify(_trip_out(conn, member_of(tid)))


@app.delete("/api/trips/<int:tid>")
def delete_trip(tid):
    t = need_trip(tid)
    if t["created_by"] != me() and not g.admin:
        return bad("Only the person who made the trip can delete it.", 403)
    conn = db.get_db()
    conn.execute("DELETE FROM trips WHERE id = ?", (tid,))
    conn.commit()
    tell_yotei({"id": tid, "name": t["name"], "start_date": None, "end_date": None}, force=True)
    return "", 204


@app.post("/api/trips/<int:tid>/invite")
def invite(tid):
    """A one-use link that makes an account and adds them to this trip. Owner only."""
    need_trip(tid)
    if not g.admin:
        return bad("Ask the server's owner for an invite link.", 403)
    code = secrets.token_urlsafe(12)
    now = now_local()
    conn = db.get_db()
    conn.execute("INSERT INTO invites (code, trip_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                 (code, tid, now.isoformat(timespec="minutes"), (now + timedelta(days=7)).isoformat(timespec="minutes")))
    conn.commit()
    return jsonify({"code": code, "expires_at": (now + timedelta(days=7)).date().isoformat()}), 201


@app.get("/api/people")
def people():
    """Everyone with an account (to add someone who already has one to a trip). Owner only."""
    if not g.admin:
        return bad("Only the server's owner can see this.", 403)
    return jsonify(db.rows(db.get_db().execute("SELECT id, username, display_name FROM users ORDER BY id")))


@app.post("/api/trips/<int:tid>/members")
def add_member(tid):
    need_trip(tid)
    if not g.admin:
        return bad("Only the server's owner can add people.", 403)
    uid = body().get("user_id")
    conn = db.get_db()
    if not conn.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone():
        return bad("No such person.")
    conn.execute("INSERT OR IGNORE INTO members (trip_id, user_id) VALUES (?, ?)", (tid, uid))
    conn.commit()
    return jsonify(_members(conn, tid))


@app.delete("/api/trips/<int:tid>/members/<int:uid>")
def remove_member(tid, uid):
    t = need_trip(tid)
    if not g.admin and uid != me():
        return bad("Only the server's owner can remove people.", 403)
    if uid == t["created_by"]:
        return bad("The person who made the trip can't be removed from it.")
    conn = db.get_db()
    conn.execute("DELETE FROM members WHERE trip_id = ? AND user_id = ?", (tid, uid))
    conn.commit()
    return "", 204


# ---------- One trip, all of it ----------

def _places(conn, tid):
    ps = db.rows(conn.execute("SELECT * FROM places WHERE trip_id = ? ORDER BY must DESC, done, COALESCE(date, '9999'), time, id", (tid,)))
    for p in ps:
        voters = [r[0] for r in conn.execute("SELECT user_id FROM votes WHERE place_id = ?", (p["id"],))]
        p["votes"] = len(voters)
        p["voted"] = me() in voters
        p["voters"] = voters
    return ps


@app.get("/api/trips/<int:tid>")
def get_trip(tid):
    t = need_trip(tid)
    conn = db.get_db()
    out = _trip_out(conn, t)
    stored = {d["date"]: d for d in db.rows(conn.execute("SELECT * FROM days WHERE trip_id = ?", (tid,)))}
    days = []
    if t["start_date"] and t["end_date"]:
        d = date.fromisoformat(t["start_date"])
        while d <= date.fromisoformat(t["end_date"]):
            iso = d.isoformat()
            days.append({"date": iso, "city": (stored.get(iso) or {}).get("city"), "notes": (stored.get(iso) or {}).get("notes")})
            d += timedelta(days=1)
    out["days"] = days
    out["places"] = _places(conn, tid)
    out["bookings"] = db.rows(conn.execute("SELECT * FROM bookings WHERE trip_id = ? ORDER BY COALESCE(starts, '9999'), id", (tid,)))
    out["todos"] = db.rows(conn.execute("SELECT * FROM todos WHERE trip_id = ? ORDER BY done, position, id", (tid,)))
    out["expenses"] = db.rows(conn.execute("SELECT * FROM expenses WHERE trip_id = ? ORDER BY COALESCE(date, created_at) DESC, id DESC", (tid,)))
    for e in out["expenses"]:
        e["split"] = json.loads(e["split"])
        e["items"] = json.loads(e["items"]) if e.get("items") else None
        e["has_receipt"] = bool(e.pop("receipt", None))
    settlements = db.rows(conn.execute("SELECT * FROM settlements WHERE trip_id = ? ORDER BY date DESC, id DESC", (tid,)))
    out["money"] = _money(conn, t, out["expenses"], settlements)
    out["payments"] = [x for x in settlements if not x["expense_id"]]
    out["phrases"] = db.rows(conn.execute("SELECT * FROM phrases WHERE trip_id = ? ORDER BY position, id", (tid,)))
    return jsonify(out)


@app.put("/api/trips/<int:tid>/days/<day>")
def set_day(tid, day):
    need_trip(tid)
    data = body()
    day = a_date(day, required=True)
    conn = db.get_db()
    conn.execute("INSERT INTO days (trip_id, date, city, notes) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT(trip_id, date) DO UPDATE SET city = excluded.city, notes = excluded.notes",
                 (tid, day, text(data, "city", 60), text(data, "notes", 2000)))
    conn.commit()
    return jsonify({"ok": True})


@app.post("/api/trips/<int:tid>/cities")
def set_cities(tid):
    """Set the city for a run of days at once (e.g. Beijing for 10-14 July)."""
    need_trip(tid)
    data = body()
    start, end = a_date(data.get("from"), True), a_date(data.get("to"), True)
    city = text(data, "city", 60)
    conn = db.get_db()
    d = date.fromisoformat(start)
    while d <= date.fromisoformat(end):
        conn.execute("INSERT INTO days (trip_id, date, city) VALUES (?, ?, ?) ON CONFLICT(trip_id, date) DO UPDATE SET city = excluded.city",
                     (tid, d.isoformat(), city))
        d += timedelta(days=1)
    conn.commit()
    return jsonify({"ok": True})


# ---------- Places ----------

def _place_fields(data, partial=False):
    out = {}
    if "name" in data or not partial:
        out["name"] = text(data, "name", 80, required=True)
    for k, n in (("city", 60), ("notes", 1000), ("local_name", 120), ("local_address", 300)):
        if k in data:
            out[k] = text(data, k, n)
    if "link" in data:
        v = (data.get("link") or "").strip()[:400]
        if v and not v.startswith(("http://", "https://")):
            raise ValueError("Links start with http:// or https://")
        out["link"] = v or None
    if "kind" in data:
        out["kind"] = data["kind"] if data["kind"] in PLACE_KINDS else "other"
    for k in ("must", "done"):
        if k in data:
            out[k] = 1 if data[k] else 0
    if "lat" in data or "lon" in data:
        out["lat"], out["lon"] = a_num(data.get("lat"), -90, 90), a_num(data.get("lon"), -180, 180)
    if "date" in data:
        out["date"] = a_date(data.get("date"))
    if "time" in data:
        out["time"] = a_time(data.get("time"))
    if "cost" in data:
        out["cost"] = a_num(data.get("cost"), 0, 1e7)
    return out


@app.post("/api/trips/<int:tid>/places")
def add_place(tid):
    need_trip(tid)
    f = _place_fields(body())
    f.update(trip_id=tid, created_by=me(), created_at=now_local().isoformat(timespec="minutes"))
    conn = db.get_db()
    pid = conn.execute(f"INSERT INTO places ({', '.join(f)}) VALUES ({', '.join('?' * len(f))})", tuple(f.values())).lastrowid
    conn.commit()
    return jsonify({"id": pid}), 201


def _own(table, rid):
    row = db.get_db().execute(f"SELECT * FROM {table} WHERE id = ?", (rid,)).fetchone()
    if not row:
        raise LookupError
    need_trip(row["trip_id"])
    return row


@app.put("/api/places/<int:pid>")
def edit_place(pid):
    _own("places", pid)
    f = _place_fields(body(), partial=True)
    conn = db.get_db()
    if f:
        conn.execute(f"UPDATE places SET {', '.join(f'{k} = ?' for k in f)} WHERE id = ?", (*f.values(), pid))
        conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/places/<int:pid>")
def delete_place(pid):
    _own("places", pid)
    conn = db.get_db()
    conn.execute("DELETE FROM places WHERE id = ?", (pid,))
    conn.commit()
    return "", 204


@app.put("/api/places/<int:pid>/vote")
def vote(pid):
    _own("places", pid)
    conn = db.get_db()
    conn.execute("INSERT OR IGNORE INTO votes (place_id, user_id) VALUES (?, ?)", (pid, me()))
    conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/places/<int:pid>/vote")
def unvote(pid):
    _own("places", pid)
    conn = db.get_db()
    conn.execute("DELETE FROM votes WHERE place_id = ? AND user_id = ?", (pid, me()))
    conn.commit()
    return jsonify({"ok": True})


_last_geo = [0.0]


@app.get("/api/geocode")
def geocode():
    """Find a place on the map (OpenStreetMap's Nominatim; at most one search a second, as they ask)."""
    q = (request.args.get("q") or "").strip()[:120]
    if len(q) < 2:
        return jsonify([])
    key = f"geo:{q.lower()}"
    cached = setting(key)
    if cached:
        return jsonify(json.loads(cached))
    wait = 1.05 - (time.time() - _last_geo[0])
    if wait > 0:
        time.sleep(wait)
    _last_geo[0] = time.time()
    try:
        r = requests.get("https://nominatim.openstreetmap.org/search",
                         params={"q": q, "format": "jsonv2", "limit": 6, "accept-language": "en"},
                         headers={"User-Agent": "Tabi trip planner (personal, self-hosted)"}, timeout=10)
        r.raise_for_status()
        found = [{"name": x.get("name") or x["display_name"].split(",")[0], "where": x["display_name"],
                  "lat": float(x["lat"]), "lon": float(x["lon"])} for x in r.json()]
    except (requests.RequestException, ValueError, KeyError):
        return bad("Map search isn't answering right now. You can still add the place without a pin.", 502)
    set_setting(key, json.dumps(found))
    db.get_db().commit()
    return jsonify(found)


# ---------- Bookings and to-dos ----------

def _booking_fields(data, partial=False):
    out = {}
    if "title" in data or not partial:
        out["title"] = text(data, "title", 100, required=True)
    if "kind" in data:
        out["kind"] = data["kind"] if data["kind"] in BOOKING_KINDS else "other"
    for k in ("starts", "ends"):
        if k in data:
            out[k] = a_datetime(data.get(k))
    for k, n in (("ref", 60), ("place", 200), ("notes", 2000)):
        if k in data:
            out[k] = text(data, k, n)
    if "status" in data:
        out["status"] = "idea" if data["status"] == "idea" else "booked"
    return out


@app.post("/api/trips/<int:tid>/bookings")
def add_booking(tid):
    need_trip(tid)
    f = _booking_fields(body())
    f.update(trip_id=tid, created_by=me())
    conn = db.get_db()
    bid = conn.execute(f"INSERT INTO bookings ({', '.join(f)}) VALUES ({', '.join('?' * len(f))})", tuple(f.values())).lastrowid
    conn.commit()
    return jsonify({"id": bid}), 201


@app.put("/api/bookings/<int:bid>")
def edit_booking(bid):
    _own("bookings", bid)
    f = _booking_fields(body(), partial=True)
    conn = db.get_db()
    if f:
        conn.execute(f"UPDATE bookings SET {', '.join(f'{k} = ?' for k in f)} WHERE id = ?", (*f.values(), bid))
        conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/bookings/<int:bid>")
def delete_booking(bid):
    _own("bookings", bid)
    conn = db.get_db()
    conn.execute("DELETE FROM bookings WHERE id = ?", (bid,))
    conn.commit()
    return "", 204


@app.post("/api/trips/<int:tid>/todos")
def add_todo(tid):
    need_trip(tid)
    data = body()
    conn = db.get_db()
    who = data.get("who")
    if who and not conn.execute("SELECT 1 FROM members WHERE trip_id = ? AND user_id = ?", (tid, who)).fetchone():
        who = None
    pos = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM todos WHERE trip_id = ?", (tid,)).fetchone()[0]
    rid = conn.execute("INSERT INTO todos (trip_id, text, who, due, position) VALUES (?, ?, ?, ?, ?)",
                       (tid, text(data, "text", 200, required=True), who, a_date(data.get("due")), pos)).lastrowid
    conn.commit()
    return jsonify({"id": rid}), 201


@app.put("/api/todos/<int:rid>")
def edit_todo(rid):
    row = _own("todos", rid)
    data = body()
    conn = db.get_db()
    if "done" in data:
        conn.execute("UPDATE todos SET done = ? WHERE id = ?", (1 if data["done"] else 0, rid))
    if "text" in data:
        conn.execute("UPDATE todos SET text = ? WHERE id = ?", (text(data, "text", 200, required=True), rid))
    if "who" in data:
        who = data["who"] if data["who"] and conn.execute(
            "SELECT 1 FROM members WHERE trip_id = ? AND user_id = ?", (row["trip_id"], data["who"])).fetchone() else None
        conn.execute("UPDATE todos SET who = ? WHERE id = ?", (who, rid))
    if "due" in data:
        conn.execute("UPDATE todos SET due = ? WHERE id = ?", (a_date(data.get("due")), rid))
    conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/todos/<int:rid>")
def delete_todo(rid):
    _own("todos", rid)
    conn = db.get_db()
    conn.execute("DELETE FROM todos WHERE id = ?", (rid,))
    conn.commit()
    return "", 204


# ---------- Money: exchange rates, costs and who owes who ----------

def fx_rates(base):
    """Rates from `base` to every currency Tabi knows (European Central Bank figures via Frankfurter), cached 12 hours."""
    key = f"fx:{base}"
    cached = setting(key)
    if cached:
        c = json.loads(cached)
        if time.time() - c["at"] < 12 * 3600:
            return c
    try:
        r = requests.get("https://api.frankfurter.app/latest", params={"from": base, "to": ",".join(x for x in CURRENCIES if x != base)},
                         timeout=10)
        r.raise_for_status()
        j = r.json()
        c = {"at": time.time(), "date": j.get("date"), "rates": {**j["rates"], base: 1.0}}
        set_setting(key, json.dumps(c))
        db.get_db().commit()
        return c
    except (requests.RequestException, ValueError, KeyError):
        return json.loads(cached) if cached else None


def to_home(amount, currency, t, rates):
    """Convert to the trip's home currency. The trip's own rate (if set) wins for its local currency."""
    if currency == t["home_currency"]:
        return amount
    if currency == t["local_currency"] and t["fx_manual"]:
        return amount / t["fx_manual"]
    if rates and currency in rates["rates"]:
        return amount / rates["rates"][currency]
    return None


def settle(balances):
    """Fewest payments that square everyone up. balances: {uid: amount (positive = is owed)}."""
    owed = sorted([[u, b] for u, b in balances.items() if b > 0.005], key=lambda x: -x[1])
    owes = sorted([[u, -b] for u, b in balances.items() if b < -0.005], key=lambda x: -x[1])
    out = []
    i = j = 0
    while i < len(owes) and j < len(owed):
        pay = min(owes[i][1], owed[j][1])
        out.append({"from": owes[i][0], "to": owed[j][0], "amount": round(pay, 2)})
        owes[i][1] -= pay
        owed[j][1] -= pay
        if owes[i][1] < 0.005:
            i += 1
        if owed[j][1] < 0.005:
            j += 1
    return out


def _parts(e, members):
    """Who paid what and who owes what for one cost, in the cost's own currency: ({uid: paid}, {uid: share})."""
    paid = {int(k): v for k, v in json.loads(e["payers"]).items()} if e.get("payers") else {e["paid_by"]: e["amount"]}
    if e.get("shares"):
        share = {int(k): v for k, v in json.loads(e["shares"]).items()}
    else:
        people = [u for u in (e["split"] if isinstance(e["split"], list) else json.loads(e["split"])) if u in members] or list(members)
        share = {u: e["amount"] / len(people) for u in people}
    return paid, share


def _debts(paid, share):
    """Who owes who for one cost: anyone whose share is more than they paid owes those who paid more than their share."""
    people = set(paid) | set(share)
    net = {u: paid.get(u, 0) - share.get(u, 0) for u in people}
    creditors = {u: v for u, v in net.items() if v > 0.005}
    total = sum(creditors.values())
    out = []
    for u, v in net.items():
        if v < -0.005 and total:
            for c, cv in creditors.items():
                out.append({"from": u, "to": c, "amount": round(-v * cv / total, 2)})
    return out


def _money(conn, t, expenses, settlements):
    rates = fx_rates(t["home_currency"])
    members = [m["id"] for m in _members(conn, t["id"])]
    paid = {u: 0.0 for u in members}
    share = {u: 0.0 for u in members}
    total, missing = 0.0, 0
    by_cat = {}
    for e in expenses:
        p, sh = _parts(e, members)
        e["payers_map"] = {str(k): round(v, 2) for k, v in p.items()}
        e["shares_map"] = {str(k): round(v, 2) for k, v in sh.items()}
        done = [x for x in settlements if x["expense_id"] == e["id"]]
        e["debts"] = []
        for d in _debts(p, sh):
            back = sum(x["amount"] for x in done if x["from_user"] == d["from"] and x["to_user"] == d["to"])
            d["paid_back"] = back >= d["amount"] - 0.01
            d["left"] = round(max(0.0, d["amount"] - back), 2)
            e["debts"].append(d)
        v = to_home(e["amount"], e["currency"], t, rates)
        if v is None:
            missing += 1
            continue
        rate = v / e["amount"]
        e["home_amount"] = round(v, 2)
        total += v
        by_cat[e["category"]] = by_cat.get(e["category"], 0) + v
        for u, a in p.items():
            if u in paid:
                paid[u] += a * rate
        for u, a in sh.items():
            if u in share:
                share[u] += a * rate
    balances = {u: paid[u] - share[u] for u in members}
    for x in settlements:  # paying someone back moves both balances towards zero
        v = to_home(x["amount"], x["currency"], t, rates)
        if v is None:
            continue
        x["home_amount"] = round(v, 2)
        if x["from_user"] in balances:
            balances[x["from_user"]] += v
        if x["to_user"] in balances:
            balances[x["to_user"]] -= v
    balances = {u: round(b, 2) for u, b in balances.items()}
    rate = t["fx_manual"] or (rates["rates"].get(t["local_currency"]) if rates else None)
    budget = _budget(t, expenses, members, rates)
    return {"budget": budget, "total": round(total, 2), "my_share": round(share.get(me(), 0), 2), "paid": {u: round(v, 2) for u, v in paid.items()},
            "share": {u: round(v, 2) for u, v in share.items()}, "balances": balances, "settle": settle(balances),
            "by_category": {k: round(v, 2) for k, v in sorted(by_cat.items(), key=lambda x: -x[1])},
            "rate": rate, "rate_date": "set by hand" if t["fx_manual"] else (rates or {}).get("date"),
            "unconverted": missing}


def _amount_map(raw, members, total, what):
    """Validate {uid: amount} that must add up to the cost."""
    if not isinstance(raw, dict):
        raise ValueError(f"{what}: amounts per person, please.")
    out = {}
    for k, v in raw.items():
        try:
            uid = int(k)
        except (TypeError, ValueError):
            raise ValueError(f"{what}: unknown person.")
        if uid not in members:
            raise ValueError(f"{what}: that person isn't on this trip.")
        a = a_num(v, 0, 1e8) or 0.0
        if a:
            out[uid] = round(a, 2)
    if not out:
        raise ValueError(f"{what}: put an amount against at least one person.")
    if abs(sum(out.values()) - total) > 0.011:
        raise ValueError(f"{what} add up to {sum(out.values()):.2f}, but the cost is {total:.2f}.")
    return out


def _expense_fields(conn, tid, data, current=None):
    """Fields for a new cost, or changes to `current`. Paid by one person or several; split equally or by amounts."""
    members = {m["id"] for m in _members(conn, tid)}
    cur = dict(current) if current else {}
    out = {}
    if "title" in data or not current:
        out["title"] = text(data, "title", 100, required=True)
    if "amount" in data or not current:
        v = a_num(data.get("amount"), 0.01, 1e8)
        if v is None:
            raise ValueError("amount is required")
        out["amount"] = v
    if "currency" in data or not current:
        c = (data.get("currency") or "").upper()
        if c not in CURRENCIES:
            raise ValueError("Pick a currency.")
        out["currency"] = c
    amount = out.get("amount", cur.get("amount"))
    if data.get("payers"):  # several people paid
        payers = _amount_map(data["payers"], members, amount, "What each person paid")
        out["payers"] = json.dumps({str(k): v for k, v in payers.items()})
        out["paid_by"] = max(payers, key=payers.get)
    elif "paid_by" in data or not current:
        if data.get("paid_by") not in members:
            raise ValueError("Who paid?")
        out["paid_by"], out["payers"] = data["paid_by"], None
    elif "amount" in data and cur.get("payers"):
        raise ValueError("The amount changed, so say again what each person paid.")
    if data.get("shares"):  # split by amounts
        shares = _amount_map(data["shares"], members, amount, "What each person owes")
        out["shares"] = json.dumps({str(k): v for k, v in shares.items()})
        out["split"] = json.dumps(sorted(shares))
    elif "split" in data or not current:
        split = [u for u in (data.get("split") or []) if u in members]
        if not split:
            raise ValueError("Split it between at least one person.")
        out["split"], out["shares"] = json.dumps(sorted(set(split))), None
    elif "amount" in data and cur.get("shares"):
        raise ValueError("The amount changed, so say again what each person owes.")
    if "items" in data:
        out["items"] = _items(data.get("items"), members)
    elif data.get("shares") is None and ("split" in data or "shares" in data):
        out["items"] = None
    if "date" in data:
        out["date"] = a_date(data.get("date"))
    if "category" in data:
        out["category"] = data["category"] if data["category"] in EXPENSE_CATS else "other"
    return out


def _items(raw, members):
    """The receipt's lines and who had each one, kept so the split can be changed later. The split itself is in shares."""
    if not raw:
        return None
    if not isinstance(raw, list) or len(raw) > 200:
        raise ValueError("Too many items.")
    out = []
    for it in raw:
        if not isinstance(it, dict):
            raise ValueError("Bad item.")
        price = a_num(it.get("price"), 0, 1e7)
        people = [u for u in (it.get("people") or []) if u in members]
        out.append({"name": (str(it.get("name") or "").strip()[:80]) or "Item", "price": round(price or 0, 2), "people": people})
    return json.dumps(out, ensure_ascii=False)


@app.post("/api/trips/<int:tid>/expenses")
def add_expense(tid):
    need_trip(tid)
    conn = db.get_db()
    f = _expense_fields(conn, tid, body())
    f.update(trip_id=tid, created_at=now_local().isoformat(timespec="minutes"))
    eid = conn.execute(f"INSERT INTO expenses ({', '.join(f)}) VALUES ({', '.join('?' * len(f))})", tuple(f.values())).lastrowid
    conn.commit()
    cost_added(conn, tid, eid)
    return jsonify({"id": eid}), 201


@app.put("/api/expenses/<int:eid>")
def edit_expense(eid):
    row = _own("expenses", eid)
    conn = db.get_db()
    f = _expense_fields(conn, row["trip_id"], body(), current=row)
    if f:
        conn.execute(f"UPDATE expenses SET {', '.join(f'{k} = ?' for k in f)} WHERE id = ?", (*f.values(), eid))
        # The split may have changed, so earlier "paid back" ticks for this cost no longer fit it.
        if any(k in f for k in ("amount", "payers", "shares", "split", "paid_by", "currency")):
            conn.execute("DELETE FROM settlements WHERE expense_id = ?", (eid,))
        conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/expenses/<int:eid>")
def delete_expense(eid):
    row = _own("expenses", eid)
    _remove_receipt(row)
    conn = db.get_db()
    conn.execute("DELETE FROM expenses WHERE id = ?", (eid,))
    conn.commit()
    return "", 204


# ---------- Receipts ----------

def _remove_receipt(row):
    if row["receipt"]:
        try:
            os.remove(os.path.join(db.RECEIPT_DIR, row["receipt"]))
        except OSError:
            pass


def _photo(data, max_side=2000):
    """Open a photo, turned the right way up, shrunk, with its location and other details dropped."""
    from PIL import Image, ImageOps
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((max_side, max_side))
    return img


@app.post("/api/expenses/<int:eid>/receipt")
def add_receipt(eid):
    row = _own("expenses", eid)
    f = request.files.get("photo")
    if not f:
        return bad("No photo sent.")
    try:
        img = _photo(f.read())
    except Exception:
        return bad("Couldn't read that photo. Try a JPEG or PNG.")
    name = f"{secrets.token_hex(16)}.jpg"
    img.save(os.path.join(db.RECEIPT_DIR, name), "JPEG", quality=82)
    _remove_receipt(row)
    conn = db.get_db()
    conn.execute("UPDATE expenses SET receipt = ? WHERE id = ?", (name, eid))
    conn.commit()
    return jsonify({"ok": True}), 201


@app.get("/api/expenses/<int:eid>/receipt")
def get_receipt(eid):
    row = _own("expenses", eid)
    if not row["receipt"]:
        return bad("No receipt.", 404)
    resp = send_from_directory(db.RECEIPT_DIR, row["receipt"], mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@app.delete("/api/expenses/<int:eid>/receipt")
def delete_receipt(eid):
    row = _own("expenses", eid)
    _remove_receipt(row)
    conn = db.get_db()
    conn.execute("UPDATE expenses SET receipt = NULL WHERE id = ?", (eid,))
    conn.commit()
    return "", 204


TOTAL_WORDS = ("total", "合计", "总计", "應付", "应付", "实付", "實付", "amount due", "balance due", "to pay", "合計")
SKIP_WORDS = TOTAL_WORDS + ("subtotal", "sub total", "小计", "小計", "tax", "vat", "税", "service", "服务费", "tip", "change", "找零",
                            "cash", "现金", "card", "visa", "mastercard", "alipay", "支付宝", "wechat", "微信", "paid", "tel", "phone",
                            "date", "time", "table", "桌", "receipt", "invoice", "发票", "no.", "order", "单号")


def read_receipt(img):
    """Pull "item ... price" lines and the total from a receipt photo with Tesseract. Best effort: people check it."""
    import re
    import pytesseract
    langs = [l for l in ("eng", "chi_sim", "jpn") if l in set(pytesseract.get_languages(config=""))] or ["eng"]
    text = pytesseract.image_to_string(img.convert("L"), lang="+".join(langs), config="--psm 6")
    price_re = re.compile(r"^(?P<name>.*?\S)\s*[:：]?\s*(?:[x×]\s*\d+\s+)?[¥￥$£€]?\s*(?P<price>\d{1,6}(?:[.,]\d{1,2})?)\s*(?:元|rmb|cny)?$", re.I)
    items, total = [], None
    for line in text.splitlines():
        line = line.strip().replace("，", ",")
        if len(line) < 3:
            continue
        m = price_re.match(line)
        if not m:
            continue
        name, price = m.group("name").strip(" .:-*"), float(m.group("price").replace(",", "."))
        low = name.lower()
        if any(w in low for w in TOTAL_WORDS) and not any(w in low for w in ("subtotal", "sub total", "小计", "小計")):
            total = price
            continue
        if any(w in low for w in SKIP_WORDS) or not re.search(r"[A-Za-z\u4e00-\u9fff\u3040-\u30ff]", name):
            continue
        name = re.sub(r"(?<=[\u4e00-\u9fff\u3040-\u30ff]) (?=[\u4e00-\u9fff\u3040-\u30ff])", "", name)  # OCR spaces out CJK
        items.append({"name": name[:80], "price": price})
    return {"items": items[:60], "total": total, "languages": langs}


@app.post("/api/receipts/read")
def receipt_read():
    f = request.files.get("photo")
    if not f:
        return bad("No photo sent.")
    try:
        img = _photo(f.read(), 2400)
    except Exception:
        return bad("Couldn't read that photo. Try a JPEG or PNG.")
    try:
        return jsonify(read_receipt(img))
    except Exception:
        return bad("Reading receipts isn't set up on the server yet. Type the items in instead.", 501)


# ---------- Paying each other back ----------

@app.post("/api/expenses/<int:eid>/paid-back")
def paid_back(eid):
    """Tick that someone has paid back their part of one cost (anyone on the trip can tick it)."""
    row = _own("expenses", eid)
    conn = db.get_db()
    members = {m["id"] for m in _members(conn, row["trip_id"])}
    who = body().get("from")
    if who not in members:
        return bad("Who paid it back?")
    e = dict(row)
    e["split"] = json.loads(e["split"])
    p, sh = _parts(e, members)
    done = db.rows(conn.execute("SELECT * FROM settlements WHERE expense_id = ?", (eid,)))
    now = now_local()
    for d in _debts(p, sh):
        if d["from"] != who:
            continue
        left = d["amount"] - sum(x["amount"] for x in done if x["from_user"] == who and x["to_user"] == d["to"])
        if left > 0.005:
            conn.execute("INSERT INTO settlements (trip_id, from_user, to_user, amount, currency, expense_id, date, created_by, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (row["trip_id"], who, d["to"], round(left, 2), row["currency"], eid, now.date().isoformat(), me(),
                          now.isoformat(timespec="minutes")))
            if d["to"] != me():
                notify_user(conn, d["to"], f"{_name(conn, who)} paid you back", f"{money_text(left, row['currency'])} for {row['title']}.", "white_check_mark")
    conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/expenses/<int:eid>/paid-back")
def not_paid_back(eid):
    _own("expenses", eid)
    try:
        who = int(request.args.get("from", ""))
    except ValueError:
        return bad("Who?")
    conn = db.get_db()
    conn.execute("DELETE FROM settlements WHERE expense_id = ? AND from_user = ?", (eid, who))
    conn.commit()
    return "", 204


@app.post("/api/trips/<int:tid>/settlements")
def add_settlement(tid):
    """Record money paid back to square up (not for one particular cost)."""
    need_trip(tid)
    data = body()
    conn = db.get_db()
    members = {m["id"] for m in _members(conn, tid)}
    frm, to = data.get("from"), data.get("to")
    if frm not in members or to not in members or frm == to:
        return bad("Pick who paid and who they paid.")
    amount = a_num(data.get("amount"), 0.01, 1e8)
    if amount is None:
        return bad("How much?")
    cur = (data.get("currency") or "").upper()
    if cur not in CURRENCIES:
        return bad("Pick a currency.")
    now = now_local()
    sid = conn.execute("INSERT INTO settlements (trip_id, from_user, to_user, amount, currency, note, date, created_by, created_at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (tid, frm, to, amount, cur, text(data, "note", 200), a_date(data.get("date")) or now.date().isoformat(),
                        me(), now.isoformat(timespec="minutes"))).lastrowid
    conn.commit()
    return jsonify({"id": sid}), 201


@app.delete("/api/settlements/<int:sid>")
def delete_settlement(sid):
    _own("settlements", sid)
    conn = db.get_db()
    conn.execute("DELETE FROM settlements WHERE id = ?", (sid,))
    conn.commit()
    return "", 204


@app.get("/api/fx")
def fx():
    base = (request.args.get("base") or "GBP").upper()
    if base not in CURRENCIES:
        return bad("Unknown currency")
    r = fx_rates(base)
    return jsonify(r) if r else bad("Exchange rates aren't available right now.", 502)


# ---------- The owner's savings goal, from Yotei ----------

@app.get("/api/savings")
def savings():
    if me() != 1:
        return bad("Not found.", 404)
    url, token = os.getenv("YOTEI_URL", "").rstrip("/"), os.getenv("YOTEI_TOKEN", "")
    if not url or not token:
        return bad("Not linked to Yotei.", 404)
    try:
        r = requests.get(f"{url}/api/tabi/savings", headers={"Authorization": f"Bearer {token}"}, timeout=6)
        r.raise_for_status()
        return jsonify(r.json())
    except requests.RequestException:
        return bad("Yotei didn't answer.", 502)



# ---------- Today (for the hub's Today page, via Yotei) ----------

@app.get("/api/today")
def today_summary():
    """The trip you're on (today's plan and budget), or the next one coming up."""
    conn = db.get_db()
    today = now_local().date().isoformat()
    trips = conn.execute("SELECT t.* FROM trips t JOIN members m ON m.trip_id = t.id WHERE m.user_id = ? "
                         "AND t.start_date IS NOT NULL AND COALESCE(t.end_date, t.start_date) >= ? ORDER BY t.start_date, t.id",
                         (me(), today)).fetchall()
    if not trips:
        return jsonify({"trip": None})
    t = trips[0]
    out = {"id": t["id"], "name": t["name"], "emoji": t["emoji"], "start": t["start_date"], "end": t["end_date"]}
    if t["start_date"] > today:
        out["days_until"] = (date.fromisoformat(t["start_date"]) - date.fromisoformat(today)).days
        _pack_fill(conn, t, me())
        p = _pack_out(conn, t, me())
        nxt = next((i["text"] for i in p["items"] if not i["packed"]), None)
        out["packing"] = {"packed": p["packed"], "total": p["total"], "fills_in": p["fills_in"], "next": nxt}
        return jsonify({"trip": out})
    end = t["end_date"] or t["start_date"]
    out["day"] = (date.fromisoformat(today) - date.fromisoformat(t["start_date"])).days + 1
    out["days"] = (date.fromisoformat(end) - date.fromisoformat(t["start_date"])).days + 1
    city = conn.execute("SELECT city FROM days WHERE trip_id = ? AND date = ?", (t["id"], today)).fetchone()
    out["city"] = city[0] if city else None
    out["plan"] = [{"name": p["name"], "time": p["time"], "done": bool(p["done"])} for p in conn.execute(
        "SELECT name, time, done FROM places WHERE trip_id = ? AND date = ? ORDER BY COALESCE(time, '99'), id", (t["id"], today))]
    expenses = db.rows(conn.execute("SELECT * FROM expenses WHERE trip_id = ?", (t["id"],)))
    for e in expenses:
        e["split"] = json.loads(e["split"])
    members = [m["id"] for m in _members(conn, t["id"])]
    try:
        out["budget"] = _budget(t, expenses, members, fx_rates(t["home_currency"]))
    except Exception:
        out["budget"] = None
    return jsonify({"trip": out})


# ---------- Spending budget ----------

def _budget(t, expenses, members, rates):
    """My spending against my daily budget (in the trip's local currency): today, and the trip so far."""
    if not t["daily_budget"]:
        return None
    local = t["local_currency"]
    today = now_local().date().isoformat()
    by_day = {}
    for e in expenses:
        _, sh = _parts(e, members)
        mine = sh.get(me(), 0)
        if not mine:
            continue
        v = to_home(mine, e["currency"], t, rates)  # to home, then to local, so every currency counts
        if v is None:
            continue
        rate = t["fx_manual"] or (rates["rates"].get(local) if rates else None) if local != t["home_currency"] else 1
        if not rate:
            continue
        day = e["date"] or e["created_at"][:10]
        by_day[day] = by_day.get(day, 0) + v * rate
    out = {"daily": t["daily_budget"], "currency": local, "today": round(by_day.get(today, 0), 2)}
    if t["start_date"] and t["end_date"]:
        start, end = t["start_date"], t["end_date"]
        if today >= start:
            last = min(today, end)
            days = (date.fromisoformat(last) - date.fromisoformat(start)).days + 1
            spent = sum(v for d, v in by_day.items() if start <= d <= last)
            out.update(days=days, spent=round(spent, 2), allowed=round(days * t["daily_budget"], 2),
                       left_today=round(t["daily_budget"] - by_day.get(today, 0), 2) if start <= today <= end else None)
        total_days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
        out["trip_total"] = round(total_days * t["daily_budget"], 2)
    return out


# ---------- Yotei: the owner's trips show as time off ----------

def tell_yotei(t, force=False):
    url, token = os.getenv("YOTEI_URL", "").rstrip("/"), os.getenv("YOTEI_TOKEN", "")
    if not url or not token or not t:
        return
    conn = db.get_db()
    if not force and not conn.execute("SELECT 1 FROM members WHERE trip_id = ? AND user_id = 1", (t["id"],)).fetchone():
        return
    try:
        requests.post(f"{url}/api/tabi/trip", timeout=5, headers={"Authorization": f"Bearer {token}"},
                      json={"id": t["id"], "name": t["name"], "start": t["start_date"], "end": t["end_date"]})
    except requests.RequestException:
        pass


# ---------- Calendar link (bookings, cities and planned places, for your phone's calendar) ----------

def _ics_text(v):
    return (v or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


@app.get("/api/trips/<int:tid>/calendar-link")
def calendar_link(tid):
    t = need_trip(tid)
    conn = db.get_db()
    token = t["cal_token"]
    if not token or request.args.get("new"):
        token = secrets.token_urlsafe(18)
        conn.execute("UPDATE trips SET cal_token = ? WHERE id = ?", (token, tid))
        conn.commit()
    return jsonify({"path": f"/cal/{token}.ics"})


@app.get("/cal/<token>.ics")
def calendar_feed(token):
    conn = db.get_db()
    t = conn.execute("SELECT * FROM trips WHERE cal_token = ?", (token,)).fetchone() if token else None
    if not t:
        return bad("Not found.", 404)
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Tabi//EN", "CALSCALE:GREGORIAN", f"X-WR-CALNAME:{_ics_text(t['name'])}"]

    def event(uid, summary, start, end=None, all_day=False, where=None, desc=None):
        lines.extend(["BEGIN:VEVENT", f"UID:{uid}@tabi", f"DTSTAMP:{stamp}", f"SUMMARY:{_ics_text(summary)}"])
        if all_day:
            lines.append(f"DTSTART;VALUE=DATE:{start.replace('-', '')}")
            lines.append(f"DTEND;VALUE=DATE:{(date.fromisoformat(end or start) + timedelta(days=1)).strftime('%Y%m%d')}")
        else:  # local time where you are, with no time zone, so it shows as written
            lines.append(f"DTSTART:{start.replace('-', '').replace(':', '')}00")
            lines.append(f"DTEND:{(end or (datetime.fromisoformat(start) + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M')).replace('-', '').replace(':', '')}00")
        if where:
            lines.append(f"LOCATION:{_ics_text(where)}")
        if desc:
            lines.append(f"DESCRIPTION:{_ics_text(desc)}")
        lines.append("END:VEVENT")

    icons = {"flight": "✈️", "train": "🚄", "stay": "🏨", "ticket": "🎟️", "visa": "🛂", "insurance": "🛡️", "other": "📄"}
    for b in conn.execute("SELECT * FROM bookings WHERE trip_id = ? AND starts IS NOT NULL", (t["id"],)):
        if b["kind"] == "stay" and b["ends"]:
            event(f"b{b['id']}-in", f"🏨 Check in: {b['title']}", b["starts"], where=b["place"], desc=f"Ref {b['ref']}" if b["ref"] else None)
            event(f"b{b['id']}-out", f"🏨 Check out: {b['title']}", b["ends"], where=b["place"])
        else:
            event(f"b{b['id']}", f"{icons.get(b['kind'], '📄')} {b['title']}", b["starts"], b["ends"], where=b["place"],
                  desc="\n".join(x for x in [f"Ref {b['ref']}" if b["ref"] else None, b["notes"]] if x))
    run_start, run_city, prev = None, None, None
    days = db.rows(conn.execute("SELECT date, city FROM days WHERE trip_id = ? AND city IS NOT NULL ORDER BY date", (t["id"],)))
    for d in days + [{"date": None, "city": None}]:
        if d["city"] != run_city or (prev and d["date"] and (date.fromisoformat(d["date"]) - date.fromisoformat(prev)).days != 1):
            if run_city:
                event(f"c{run_start}", f"📍 {run_city}", run_start, prev, all_day=True)
            run_start, run_city = d["date"], d["city"]
        prev = d["date"]
    for p in conn.execute("SELECT * FROM places WHERE trip_id = ? AND date IS NOT NULL", (t["id"],)):
        if p["time"]:
            event(f"p{p['id']}", p["name"], f"{p['date']}T{p['time']}", where=p["local_address"] or p["city"], desc=p["notes"])
        else:
            event(f"p{p['id']}", p["name"], p["date"], all_day=True, where=p["local_address"] or p["city"], desc=p["notes"])
    lines.append("END:VCALENDAR")
    from flask import Response
    return Response("\r\n".join(lines) + "\r\n", mimetype="text/calendar",
                    headers={"Content-Disposition": f'inline; filename="{t["name"]}.ics"', "Cache-Control": "no-cache"})


# ---------- Weather for each city on its days (forecasts go about two weeks ahead) ----------

WEATHER = {0: ("☀️", "Clear"), 1: ("🌤️", "Mostly clear"), 2: ("⛅", "Partly cloudy"), 3: ("☁️", "Cloudy"), 45: ("🌫️", "Fog"), 48: ("🌫️", "Fog"),
           51: ("🌦️", "Drizzle"), 53: ("🌦️", "Drizzle"), 55: ("🌦️", "Drizzle"), 61: ("🌧️", "Rain"), 63: ("🌧️", "Rain"), 65: ("🌧️", "Heavy rain"),
           71: ("🌨️", "Snow"), 73: ("🌨️", "Snow"), 75: ("🌨️", "Heavy snow"), 80: ("🌦️", "Showers"), 81: ("🌧️", "Showers"), 82: ("⛈️", "Heavy showers"),
           95: ("⛈️", "Thunderstorms"), 96: ("⛈️", "Thunderstorms"), 99: ("⛈️", "Thunderstorms")}


def _city_spot(name):
    key = f"city:{name.lower()}"
    hit = setting(key)
    if hit:
        return json.loads(hit) or None
    try:
        r = requests.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": name, "count": 1, "language": "en"}, timeout=8)
        r.raise_for_status()
        res = (r.json().get("results") or [None])[0]
        spot = {"lat": res["latitude"], "lon": res["longitude"]} if res else None
    except (requests.RequestException, ValueError, KeyError):
        return None
    set_setting(key, json.dumps(spot))
    db.get_db().commit()
    return spot


@app.get("/api/trips/<int:tid>/weather")
def weather(tid):
    need_trip(tid)
    conn = db.get_db()
    today = now_local().date()
    last = today + timedelta(days=15)
    days = db.rows(conn.execute("SELECT date, city FROM days WHERE trip_id = ? AND city IS NOT NULL AND date >= ? AND date <= ?",
                                (tid, today.isoformat(), last.isoformat())))
    out = {}
    by_city = {}
    for d in days:
        by_city.setdefault(d["city"], []).append(d["date"])
    for city, dates in by_city.items():
        spot = _city_spot(city)
        if not spot:
            continue
        key = f"wx:{city.lower()}:{today.isoformat()}"
        cached = setting(key)
        data = json.loads(cached) if cached else None
        if not data or time.time() - data.get("at", 0) > 3 * 3600:
            try:
                r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=8, params={
                    "latitude": spot["lat"], "longitude": spot["lon"], "timezone": "auto", "forecast_days": 16,
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
                r.raise_for_status()
                data = {"at": time.time(), "daily": r.json()["daily"]}
                set_setting(key, json.dumps(data))
                conn.commit()
            except (requests.RequestException, ValueError, KeyError):
                continue
        dl = data["daily"]
        for i, day in enumerate(dl["time"]):
            if day in dates:
                code = dl["weather_code"][i]
                icon, words = WEATHER.get(code, ("🌡️", "Weather"))
                out[day] = {"icon": icon, "words": words, "max": round(dl["temperature_2m_max"][i]), "min": round(dl["temperature_2m_min"][i]),
                            "rain": dl["precipitation_probability_max"][i], "city": city}
    return jsonify(out)


# ---------- Ready-made checklists ----------

CHECKLISTS = {
    "china": ["Check whether you need a visa for China (rules change, so check GOV.UK travel advice)",
              "Passport valid for at least 6 months after you get home, with blank pages",
              "Travel insurance", "Alipay set up with your bank card added (most places don't take cash or foreign cards)",
              "WeChat set up, with WeChat Pay and your card added", "A VPN on your phone if you need Google, WhatsApp or Instagram",
              "Offline maps that work in China (Apple Maps or Amap; Google Maps is unreliable there)",
              "Trip.com or the 12306 app for trains, with your passport details added", "Data: an eSIM or roaming plan that works in China",
              "Some cash in yuan for backup", "Plug adapter (China uses types A, C and I)",
              "Translation app with Chinese downloaded for offline use", "Tell your bank you're travelling",
              "Save hotel names and addresses in Chinese (phrase cards)"],
    "japan": ["Working holiday visa: check the requirements and apply in time", "Passport valid for the whole stay",
              "Travel and health insurance for the whole stay", "Proof of funds for the visa",
              "Job lined up, or a list of ski resorts to apply to", "Somewhere to stay for the first weeks",
              "Residence card and address registration when you arrive", "Japanese bank account and phone plan",
              "IC card (Suica or Pasmo) for trains", "Plug adapter (Japan uses type A)", "Yen in cash (cash is still common)"],
    "packing": ["Passport", "Phone charger and power bank", "Plug adapters", "Headphones", "Medicines and a small first-aid kit",
                "Toiletries", "Clothes for the weather", "Comfortable walking shoes", "Rain jacket or umbrella", "Sunglasses and sun cream",
                "Copies of bookings and documents (saved offline)", "Bank cards (two, kept apart)", "Reusable water bottle", "Day bag"],
}


@app.post("/api/trips/<int:tid>/todos/template")
def add_checklist(tid):
    need_trip(tid)
    items = CHECKLISTS.get(body().get("name"))
    if not items:
        return bad("Unknown checklist.")
    conn = db.get_db()
    have = {r[0].lower() for r in conn.execute("SELECT text FROM todos WHERE trip_id = ?", (tid,))}
    pos = conn.execute("SELECT COALESCE(MAX(position), 0) FROM todos WHERE trip_id = ?", (tid,)).fetchone()[0]
    added = 0
    for text_ in items:
        if text_.lower() not in have:
            pos += 1
            added += 1
            conn.execute("INSERT INTO todos (trip_id, text, position) VALUES (?, ?, ?)", (tid, text_, pos))
    conn.commit()
    return jsonify({"added": added})


# ---------- Packing: everyone's own list, filled in by itself three weeks before the trip ----------

PACK_DAYS = 21  # how long before a trip the list fills itself in
PACK_BASE = ["Passport", "Phone charger and power bank", "Headphones", "Bank cards (two, kept apart)", "Some cash in the local money",
             "Toiletries", "Medicines and plasters", "Comfortable walking shoes", "Day bag", "Reusable water bottle",
             "Copies of bookings and documents (saved offline)", "Pyjamas", "Underwear and socks"]
PACK_PLACES = {  # by the trip's local currency
    "CNY": ["Plug adapter (China: types A, C and I)", "Pocket tissues and hand gel (many toilets have no paper)",
            "Phone with Alipay, WeChat and a VPN ready"],
    "JPY": ["Plug adapter (Japan: type A)", "Coin purse (lots of yen coins)", "Small towel (few hand dryers)"],
    "EUR": ["Plug adapter (Europe: type C)"], "USD": ["Plug adapter (USA: type A or B)"],
    "AUD": ["Plug adapter (Australia: type I)", "Sun cream and a hat"],
}


def _days_until(t):
    if not t["start_date"]:
        return None
    return (date.fromisoformat(t["start_date"]) - now_local().date()).days


def _pack_add(conn, tid, uid, texts, why=None):
    have = {r[0].lower() for r in conn.execute("SELECT text FROM packing WHERE trip_id = ? AND user_id = ?", (tid, uid))}
    pos = conn.execute("SELECT COALESCE(MAX(position), 0) FROM packing WHERE trip_id = ? AND user_id = ?", (tid, uid)).fetchone()[0]
    added = 0
    for text_ in texts:
        if text_.lower() in have:
            continue
        pos += 1
        added += 1
        have.add(text_.lower())
        conn.execute("INSERT INTO packing (trip_id, user_id, text, why, position) VALUES (?, ?, ?, ?, ?)", (tid, uid, text_, why, pos))
    return added


def _forecast_extras(tid):
    """Things to pack for the forecast in the trip's cities (only once it's within about two weeks)."""
    try:
        wx = weather(tid).get_json() or {}
    except Exception:
        return []
    if not wx:
        return []
    days = list(wx.values())
    out = []
    if any((d.get("rain") or 0) >= 50 for d in days):
        out.append("Umbrella or rain jacket")
    if any(d.get("min") is not None and d["min"] <= 5 for d in days):
        out.append("Warm coat, hat and gloves")
    if any(d.get("max") is not None and d["max"] >= 27 for d in days):
        out += ["Sun cream, sunglasses and a hat", "Light, cool clothes"]
    return out


def _pack_fill(conn, t, uid, force=False):
    """Fill this person's list once the trip is three weeks away (or now, if asked), and add weather bits once there's a forecast."""
    until = _days_until(t)
    if until is None or (until < -1 and not force):
        return
    st = conn.execute("SELECT * FROM packing_filled WHERE trip_id = ? AND user_id = ?", (t["id"], uid)).fetchone()
    stamp = now_local().isoformat(timespec="minutes")
    if not (st and st["filled_at"]) and (force or until <= PACK_DAYS):
        texts = list(PACK_BASE)
        if t["end_date"]:
            n = (date.fromisoformat(t["end_date"]) - date.fromisoformat(t["start_date"])).days + 1
            texts.insert(6, f"Clothes for {n} day{'s' if n != 1 else ''} (or fewer, if you'll wash)")
        texts += PACK_PLACES.get(t["local_currency"], [])
        _pack_add(conn, t["id"], uid, texts)
        conn.execute("INSERT INTO packing_filled (trip_id, user_id, filled_at) VALUES (?, ?, ?) "
                     "ON CONFLICT(trip_id, user_id) DO UPDATE SET filled_at = excluded.filled_at", (t["id"], uid, stamp))
        st = conn.execute("SELECT * FROM packing_filled WHERE trip_id = ? AND user_id = ?", (t["id"], uid)).fetchone()
    if st and st["filled_at"] and not st["weather_at"] and until <= 14:
        extras = _forecast_extras(t["id"])
        if extras:
            _pack_add(conn, t["id"], uid, extras, "forecast")
            conn.execute("UPDATE packing_filled SET weather_at = ? WHERE trip_id = ? AND user_id = ?", (stamp, t["id"], uid))
    conn.commit()


def _pack_out(conn, t, uid):
    items = db.rows(conn.execute("SELECT id, text, packed, why FROM packing WHERE trip_id = ? AND user_id = ? ORDER BY packed, position, id",
                                 (t["id"], uid)))
    st = conn.execute("SELECT filled_at FROM packing_filled WHERE trip_id = ? AND user_id = ?", (t["id"], uid)).fetchone()
    until = _days_until(t)
    return {"items": items, "packed": sum(1 for i in items if i["packed"]), "total": len(items),
            "filled": bool(st and st["filled_at"]),
            "fills_in": max(0, until - PACK_DAYS) if until is not None and not (st and st["filled_at"]) and until > PACK_DAYS else None}


@app.get("/api/trips/<int:tid>/packing")
def get_packing(tid):
    t = need_trip(tid)
    conn = db.get_db()
    _pack_fill(conn, t, me())
    return jsonify(_pack_out(conn, t, me()))


@app.post("/api/trips/<int:tid>/packing/fill")
def fill_packing(tid):
    t = need_trip(tid)
    conn = db.get_db()
    _pack_fill(conn, t, me(), force=True)
    return jsonify(_pack_out(conn, t, me()))


@app.post("/api/trips/<int:tid>/packing")
def add_packing(tid):
    t = need_trip(tid)
    text_ = (body().get("text") or "").strip()
    if not text_ or len(text_) > 120:
        return bad("Type what to pack (120 characters at most).")
    conn = db.get_db()
    if not _pack_add(conn, tid, me(), [text_]):
        return bad("That's already on your list.")
    conn.commit()
    return jsonify(_pack_out(conn, t, me())), 201


def _own_pack(pid):
    row = db.get_db().execute("SELECT * FROM packing WHERE id = ? AND user_id = ?", (pid, me())).fetchone()
    if not row:
        raise LookupError
    return row


@app.put("/api/packing/<int:pid>")
def edit_packing(pid):
    row = _own_pack(pid)
    data = body()
    conn = db.get_db()
    if "packed" in data:
        conn.execute("UPDATE packing SET packed = ? WHERE id = ?", (1 if data["packed"] else 0, pid))
    if "text" in data:
        text_ = (data.get("text") or "").strip()
        if not text_ or len(text_) > 120:
            return bad("Type what to pack (120 characters at most).")
        conn.execute("UPDATE packing SET text = ? WHERE id = ?", (text_, pid))
    conn.commit()
    return jsonify(_pack_out(conn, need_trip(row["trip_id"]), me()))


@app.delete("/api/packing/<int:pid>")
def delete_packing(pid):
    row = _own_pack(pid)
    conn = db.get_db()
    conn.execute("DELETE FROM packing WHERE id = ?", (pid,))
    conn.commit()
    return jsonify(_pack_out(conn, need_trip(row["trip_id"]), me()))


# ---------- Phrase cards ----------

@app.post("/api/trips/<int:tid>/phrases")
def add_phrase(tid):
    need_trip(tid)
    data = body()
    conn = db.get_db()
    pos = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM phrases WHERE trip_id = ?", (tid,)).fetchone()[0]
    pid = conn.execute("INSERT INTO phrases (trip_id, english, local, note, position) VALUES (?, ?, ?, ?, ?)",
                       (tid, text(data, "english", 200, True), text(data, "local", 400, True), text(data, "note", 200), pos)).lastrowid
    conn.commit()
    return jsonify({"id": pid}), 201


@app.put("/api/phrases/<int:pid>")
def edit_phrase(pid):
    _own("phrases", pid)
    data = body()
    conn = db.get_db()
    conn.execute("UPDATE phrases SET english = ?, local = ?, note = ? WHERE id = ?",
                 (text(data, "english", 200, True), text(data, "local", 400, True), text(data, "note", 200), pid))
    conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/phrases/<int:pid>")
def delete_phrase(pid):
    _own("phrases", pid)
    conn = db.get_db()
    conn.execute("DELETE FROM phrases WHERE id = ?", (pid,))
    conn.commit()
    return "", 204


STARTER_PHRASES = {"CNY": [("Hello", "你好 (nǐ hǎo)"), ("Thank you", "谢谢 (xiè xie)"), ("How much is this?", "这个多少钱？(zhè ge duō shǎo qián?)"),
                           ("Please take me to this address", "请带我去这个地址"), ("Where is the toilet?", "厕所在哪里？"),
                           ("I don't eat meat", "我不吃肉"), ("No spicy food, please", "请不要辣"), ("The bill, please", "买单"),
                           ("Can I pay with Alipay?", "可以用支付宝吗？"), ("I'm allergic to nuts", "我对坚果过敏")],
                   "JPY": [("Hello", "こんにちは (konnichiwa)"), ("Thank you", "ありがとうございます"), ("Excuse me", "すみません (sumimasen)"),
                           ("How much is this?", "これはいくらですか？"), ("Please take me to this address", "この住所までお願いします"),
                           ("Where is the toilet?", "トイレはどこですか？"), ("The bill, please", "お会計お願いします")]}


@app.post("/api/trips/<int:tid>/phrases/starter")
def starter_phrases(tid):
    t = need_trip(tid)
    items = STARTER_PHRASES.get(t["local_currency"])
    if not items:
        return bad("No starter phrases for this trip's country yet. Add your own.")
    conn = db.get_db()
    have = {r[0] for r in conn.execute("SELECT english FROM phrases WHERE trip_id = ?", (tid,))}
    pos = conn.execute("SELECT COALESCE(MAX(position), 0) FROM phrases WHERE trip_id = ?", (tid,)).fetchone()[0]
    for en, loc in items:
        if en not in have:
            pos += 1
            conn.execute("INSERT INTO phrases (trip_id, english, local, position) VALUES (?, ?, ?, ?)", (tid, en, loc, pos))
    conn.commit()
    return jsonify({"ok": True})


# ---------- Travel diary ----------

def _diary(conn, tid):
    entries = db.rows(conn.execute("SELECT d.*, u.display_name AS user_name FROM diary d JOIN users u ON u.id = d.user_id "
                                   "WHERE d.trip_id = ? ORDER BY d.date, d.user_id", (tid,)))
    for e in entries:
        e["photos"] = db.rows(conn.execute("SELECT id, caption FROM diary_photos WHERE diary_id = ? ORDER BY id", (e["id"],)))
        e["mine"] = e["user_id"] == me()
    return entries


@app.get("/api/trips/<int:tid>/diary")
def get_diary(tid):
    need_trip(tid)
    return jsonify(_diary(db.get_db(), tid))


def _diary_entry(conn, tid, day):
    row = conn.execute("SELECT * FROM diary WHERE trip_id = ? AND user_id = ? AND date = ?", (tid, me(), day)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO diary (trip_id, user_id, date, text, updated_at) VALUES (?, ?, ?, NULL, ?)",
                        (tid, me(), day, now_local().isoformat(timespec="minutes"))).lastrowid


@app.put("/api/trips/<int:tid>/diary/<day>")
def write_diary(tid, day):
    need_trip(tid)
    day = a_date(day, True)
    conn = db.get_db()
    did = _diary_entry(conn, tid, day)
    conn.execute("UPDATE diary SET text = ?, updated_at = ? WHERE id = ?",
                 (text(body(), "text", 5000), now_local().isoformat(timespec="minutes"), did))
    conn.commit()
    return jsonify({"id": did})


@app.post("/api/trips/<int:tid>/diary/<day>/photos")
def add_diary_photos(tid, day):
    need_trip(tid)
    day = a_date(day, True)
    files = request.files.getlist("photo")
    if not files:
        return bad("No photo sent.")
    conn = db.get_db()
    did = _diary_entry(conn, tid, day)
    added = 0
    for f in files[:20]:
        try:
            img = _photo(f.read(), 1800)
        except Exception:
            continue
        name = f"{secrets.token_hex(16)}.jpg"
        img.save(os.path.join(db.PHOTO_DIR, name), "JPEG", quality=82)
        conn.execute("INSERT INTO diary_photos (diary_id, filename, created_at) VALUES (?, ?, ?)",
                     (did, name, now_local().isoformat(timespec="minutes")))
        added += 1
    conn.commit()
    return jsonify({"added": added}), 201 if added else 400


def _diary_photo(pid):
    row = db.get_db().execute("SELECT p.*, d.trip_id, d.user_id FROM diary_photos p JOIN diary d ON d.id = p.diary_id WHERE p.id = ?",
                              (pid,)).fetchone()
    if not row:
        raise LookupError
    need_trip(row["trip_id"])
    return row


@app.get("/api/diary-photos/<int:pid>")
def diary_photo(pid):
    row = _diary_photo(pid)
    resp = send_from_directory(db.PHOTO_DIR, row["filename"], mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=31536000"
    return resp


@app.delete("/api/diary-photos/<int:pid>")
def delete_diary_photo(pid):
    row = _diary_photo(pid)
    if row["user_id"] != me():
        return bad("You can only remove your own photos.", 403)
    try:
        os.remove(os.path.join(db.PHOTO_DIR, row["filename"]))
    except OSError:
        pass
    conn = db.get_db()
    conn.execute("DELETE FROM diary_photos WHERE id = ?", (pid,))
    conn.commit()
    return "", 204


# ---------- Phone reminders (ntfy) ----------

def user_setting(uid, key, default=""):
    row = db.get_db().execute("SELECT value FROM user_settings WHERE user_id = ? AND key = ?", (uid, key)).fetchone()
    return row[0] if row and row[0] is not None else default


def _name(conn, uid):
    r = conn.execute("SELECT display_name FROM users WHERE id = ?", (uid,)).fetchone()
    return r[0] if r else "Someone"


def money_text(v, cur):
    return f"{SYMBOLS.get(cur, cur + ' ')}{v:,.2f}".replace(".00", "")


def ntfy(topic, title, message, tags="airplane"):
    if not topic:
        return False
    head = {"Title": title if title.isascii() else f"=?UTF-8?B?{__import__('base64').b64encode(title.encode()).decode()}?=", "Tags": tags}
    try:
        return requests.post(f"https://ntfy.sh/{urllib.parse.quote(topic)}", data=message.encode(), headers=head, timeout=8).ok
    except requests.RequestException:
        return False


def notify_user(conn, uid, title, message, tags="airplane", kind="costs"):
    if user_setting(uid, f"alert_{kind}", "1") != "1":
        return False
    return ntfy(user_setting(uid, "ntfy_topic"), title, message, tags)


def cost_added(conn, tid, eid):
    """Tell the others on the trip when someone adds a cost, with what they owe for it."""
    t = conn.execute("SELECT * FROM trips WHERE id = ?", (tid,)).fetchone()
    e = dict(conn.execute("SELECT * FROM expenses WHERE id = ?", (eid,)).fetchone())
    e["split"] = json.loads(e["split"])
    members = [m["id"] for m in _members(conn, tid)]
    _, sh = _parts(e, members)
    who = _name(conn, me())
    for u in members:
        if u == me():
            continue
        mine = sh.get(u, 0)
        msg = f"{money_text(e['amount'], e['currency'])} for {e['title']}." + (f" Your share: {money_text(mine, e['currency'])}." if mine else "")
        notify_user(conn, u, f"{who} added a cost to {t['name']}", msg, "moneybag")


@app.get("/api/me/alerts")
def get_alerts():
    return jsonify({"topic": user_setting(me(), "ntfy_topic"), "costs": user_setting(me(), "alert_costs", "1") == "1",
                    "travel": user_setting(me(), "alert_travel", "1") == "1", "morning": user_setting(me(), "alert_morning", "1") == "1",
                    "budget": user_setting(me(), "alert_budget", "1") == "1"})


@app.put("/api/me/alerts")
def put_alerts():
    data = body()
    conn = db.get_db()
    topic = (data.get("topic") or "").strip()
    if topic and (not 6 <= len(topic) <= 64 or not all(c.isalnum() or c in "-_" for c in topic)):
        return bad("A topic is 6-64 letters, numbers, - or _.")
    for k, v in (("ntfy_topic", topic), ("alert_costs", "1" if data.get("costs") else "0"),
                 ("alert_travel", "1" if data.get("travel") else "0"), ("alert_morning", "1" if data.get("morning") else "0"),
                 ("alert_budget", "1" if data.get("budget", True) else "0")):
        conn.execute("INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?) ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value",
                     (me(), k, v))
    conn.commit()
    return get_alerts()


@app.post("/api/me/alerts/test")
def test_alert():
    topic = user_setting(me(), "ntfy_topic")
    if not topic:
        return bad("Add your ntfy topic first.")
    return jsonify({"ok": True}) if ntfy(topic, "Tabi", "Reminders work. ✈️", "white_check_mark") else bad("ntfy didn't take it. Check the topic.", 502)


def _spent_by_person(t, expenses, members, rates, upto):
    """Each person's share of the costs so far (up to and including `upto`), in the trip's local currency."""
    local = t["local_currency"]
    rate = 1 if local == t["home_currency"] else (t["fx_manual"] or (rates["rates"].get(local) if rates else None))
    out = {u: 0.0 for u in members}
    if not rate:
        return None
    for e in expenses:
        if (e["date"] or e["created_at"][:10]) > upto:
            continue
        _, sh = _parts(e, members)
        for u, a in sh.items():
            v = to_home(a, e["currency"], t, rates)
            if v is not None and u in out:
                out[u] += v * rate
    return out


def budget_tonight(conn, t, today):
    """The nightly message for each person on a trip with a daily budget: today, the trip so far, and everyone's running totals."""
    expenses = db.rows(conn.execute("SELECT * FROM expenses WHERE trip_id = ?", (t["id"],)))
    for e in expenses:
        e["split"] = json.loads(e["split"])
    people = _members(conn, t["id"])
    members = [m["id"] for m in people]
    rates = fx_rates(t["home_currency"])
    totals = _spent_by_person(t, expenses, members, rates, today)
    cur = t["local_currency"]
    day_n = (date.fromisoformat(today) - date.fromisoformat(t["start_date"])).days + 1
    sent = 0
    for m in people:
        g.uid = m["id"]  # _budget works out "my" share
        b = _budget(t, expenses, members, rates)
        if not b:
            continue
        left = b["daily"] - b["today"]
        title = f"💴 Day {day_n}: {money_text(b['today'], cur)} of {money_text(b['daily'], cur)}"
        lines = [f"{money_text(-left, cur)} over today's budget." if left < 0 else f"{money_text(left, cur)} under today's budget."]
        if b.get("spent") is not None:
            diff = b["allowed"] - b["spent"]
            lines.append(f"Trip so far: {money_text(b['spent'], cur)} of {money_text(b['allowed'], cur)} "
                         f"({money_text(abs(diff), cur)} {'left' if diff >= 0 else 'over'}).")
        if totals and len(people) > 1:
            lines.append("Everyone so far: " + " · ".join(
                f"{'You' if p['id'] == m['id'] else p['display_name']} {money_text(totals[p['id']], cur)}" for p in people))
        if notify_user(conn, m["id"], title, "\n".join(lines), "moneybag", "budget"):
            sent += 1
    return sent


def _once(conn, key):
    if conn.execute("SELECT 1 FROM notified WHERE key = ?", (key,)).fetchone():
        return False
    conn.execute("INSERT INTO notified (key, at) VALUES (?, ?)", (key, now_local().isoformat(timespec="minutes")))
    return True


@app.cli.command("remind")
def remind():
    """Every 10 minutes (cron): flights and trains in 2 hours, check-out mornings, and a morning plan on each trip day."""
    conn = db.connect()
    g.db = conn
    now = now_local()
    today = now.date().isoformat()
    soon = (now + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    icons = {"flight": ("✈️", "airplane"), "train": ("🚄", "train"), "ticket": ("🎟️", "ticket")}
    for t in conn.execute("SELECT * FROM trips").fetchall():
        members = [r[0] for r in conn.execute("SELECT user_id FROM members WHERE trip_id = ?", (t["id"],))]
        # Departures in the next two hours
        for b in conn.execute("SELECT * FROM bookings WHERE trip_id = ? AND status = 'booked' AND kind IN ('flight', 'train', 'ticket') "
                              "AND starts > ? AND starts <= ?", (t["id"], now.strftime("%Y-%m-%dT%H:%M"), soon)):
            if _once(conn, f"soon:{b['id']}:{b['starts']}"):
                icon, tag = icons[b["kind"]]
                for u in members:
                    notify_user(conn, u, f"{icon} {b['title']} at {b['starts'][11:16]}",
                                " · ".join(x for x in [b["place"], f"Ref {b['ref']}" if b["ref"] else None] if x) or "In about two hours.", tag, "travel")
        # Check-out mornings, at 08:00
        if now.hour >= 8:
            for b in conn.execute("SELECT * FROM bookings WHERE trip_id = ? AND kind = 'stay' AND substr(ends, 1, 10) = ?", (t["id"], today)):
                if _once(conn, f"out:{b['id']}:{today}"):
                    for u in members:
                        notify_user(conn, u, f"🏨 Check out by {b['ends'][11:16]}", b["title"], "hotel", "travel")
        # Morning plan on each day of the trip, at 08:00
        if t["start_date"] and t["start_date"] <= today <= (t["end_date"] or today) and now.hour >= 8 and _once(conn, f"morning:{t['id']}:{today}"):
            day = conn.execute("SELECT city FROM days WHERE trip_id = ? AND date = ?", (t["id"], today)).fetchone()
            plan = [f"{p['time'] + ' ' if p['time'] else ''}{p['name']}" for p in
                    conn.execute("SELECT * FROM places WHERE trip_id = ? AND date = ? ORDER BY COALESCE(time, '99')", (t["id"], today))]
            moves = [f"{b['starts'][11:16]} {b['title']}" for b in
                     conn.execute("SELECT * FROM bookings WHERE trip_id = ? AND substr(starts, 1, 10) = ? ORDER BY starts", (t["id"], today))]
            n = (date.fromisoformat(today) - date.fromisoformat(t["start_date"])).days + 1
            msg = "\n".join(moves + plan) or "Nothing planned yet. Enjoy the day."
            for u in members:
                notify_user(conn, u, f"Day {n}{' in ' + day['city'] if day and day['city'] else ''}", msg, "sunrise", "morning")
        # Budget, each night of the trip at 21:00: today's spending against the daily budget, the trip so far, everyone's totals
        if (t["daily_budget"] and t["start_date"] and t["start_date"] <= today <= (t["end_date"] or today)
                and now.hour >= 21 and _once(conn, f"budget:{t['id']}:{today}")):
            try:
                budget_tonight(conn, t, today)
            except Exception as e:
                print(f"Budget alert: {e}")
    conn.commit()
    conn.close()


# ---------- Settings, CSV export, updates ----------

@app.get("/api/settings")
def get_settings():
    return jsonify({"is_admin": bool(g.admin), "hub_url": setting("hub_url"), "currencies": CURRENCIES, "symbols": SYMBOLS,
                    "yotei_linked": bool(os.getenv("YOTEI_URL") and os.getenv("YOTEI_TOKEN")), "version": _git("log", "-1", "--format=%h %cd", "--date=short")})


@app.put("/api/settings")
def put_settings():
    if not g.admin:
        return bad("Only the server's owner can change these.", 403)
    v = (body().get("hub_url") or "").strip()
    if v and not v.startswith(("http://", "https://")):
        return bad("hub_url must start with http:// or https://")
    set_setting("hub_url", v)
    db.get_db().commit()
    return get_settings()


APP_DIR = os.path.dirname(FRONTEND)


def _git(*args):
    import subprocess
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, timeout=5, cwd=APP_DIR).stdout.strip()
    except Exception:
        return ""


def _update_script():
    yotei = os.path.join(os.getenv("YOTEI_DIR") or os.path.expanduser("~/Yotei"), "deploy", "update.sh")
    if os.path.exists(yotei):
        return yotei, os.path.expanduser("~/yotei-update.log")
    return os.path.join(APP_DIR, "deploy", "update.sh"), os.path.expanduser("~/tabi-update.log")


@app.get("/api/version")
def version():
    out = {"commit": _git("rev-parse", "--short", "HEAD"), "message": _git("log", "-1", "--format=%s"), "log": []}
    if g.admin:
        try:
            with open(_update_script()[1], encoding="utf-8", errors="replace") as f:
                out["log"] = f.read().splitlines()[-12:]
        except OSError:
            pass
    return jsonify(out)


@app.post("/api/update")
def update_now():
    if not g.admin:
        return bad("Only the server's owner can update it.", 403)
    import getpass
    import subprocess
    script, log = _update_script()
    cmd = ["sudo", "-n", "systemd-run", "--no-block", "--collect", f"--unit=tabi-update-{int(time.time())}",
           "-p", f"User={getpass.getuser()}", "-p", f"StandardOutput=append:{log}", "-p", f"StandardError=append:{log}",
           "/bin/bash", script]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            raise RuntimeError(r.stderr)
    except Exception:
        with open(log, "a") as f:
            subprocess.Popen(["/bin/bash", script], stdout=f, stderr=f, start_new_session=True, cwd=APP_DIR)
    return jsonify({"started": True, "commit": _git("rev-parse", "--short", "HEAD")}), 202


# ---------- Starting data ----------

CHINA_MUST = [  # (name, city, kind, lat, lon) — the must-dos agreed with Jack
    ("Great Wall (Mutianyu)", "Beijing", "sight", 40.4319, 116.5704),
    ("Forbidden City", "Beijing", "sight", 39.9163, 116.3972),
    ("Terracotta Army", "Xi'an", "sight", 34.3853, 109.2785),
    ("Tianmen Mountain", "Zhangjiajie", "activity", 29.0505, 110.4823),
    ("Sky Ladder via ferrata", "Zhangjiajie", "activity", None, None),
    ("Chengdu Research Base of Giant Panda Breeding", "Chengdu", "sight", 30.7352, 104.1458),
]


@app.cli.command("seed")
def seed():
    """Make the China trip (with the must-dos) and a private Japan trip, if there are no trips yet."""
    conn = db.connect()
    if conn.execute("SELECT 1 FROM trips").fetchone():
        print("There are trips already; nothing added.")
        return
    now = now_local().isoformat(timespec="minutes")
    cid = conn.execute("INSERT INTO trips (name, start_date, end_date, home_currency, local_currency, emoji, created_by, created_at) "
                       "VALUES ('China', '2027-07-10', '2027-07-31', 'GBP', 'CNY', '🇨🇳', 1, ?)", (now,)).lastrowid
    conn.execute("INSERT INTO members (trip_id, user_id) VALUES (?, 1)", (cid,))
    for name, city, kind, lat, lon in CHINA_MUST:
        conn.execute("INSERT INTO places (trip_id, name, city, kind, must, lat, lon, created_by, created_at) VALUES (?, ?, ?, ?, 1, ?, ?, 1, ?)",
                     (cid, name, city, kind, lat, lon, now))
    conn.execute("INSERT INTO bookings (trip_id, kind, title, place, status, created_by) "
                 "VALUES (?, 'flight', 'Flights: Dublin ⇄ Beijing', 'Dublin ⇄ Beijing', 'booked', 1)", (cid,))
    jid = conn.execute("INSERT INTO trips (name, home_currency, local_currency, emoji, link_savings, notes, created_by, created_at) "
                       "VALUES ('Japan working holiday', 'GBP', 'JPY', '🇯🇵', 1, 'Ski resort job, from late 2027.', 1, ?)", (now,)).lastrowid
    conn.execute("INSERT INTO members (trip_id, user_id) VALUES (?, 1)", (jid,))
    conn.commit()
    conn.close()
    print("Added the China trip and a private Japan trip.")
