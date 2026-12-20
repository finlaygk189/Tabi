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


def _owner_password():
    return os.getenv("TABI_PASSWORD", "")


@app.before_request
def require_login():
    uid = session.get("uid")
    if not _owner_password() and not uid:
        uid = 1  # no password set (trying it on a PC)
    if uid:
        row = db.get_db().execute("SELECT id, is_admin FROM users WHERE id = ?", (uid,)).fetchone()
        if row:
            g.uid, g.admin = row["id"], bool(row["is_admin"])
            return None
        session.clear()
    path = request.path
    if path.startswith("/api/") and path not in PUBLIC_API:
        return jsonify({"error": "Please log in"}), 401
    if path in ("/", "/index.html"):
        return redirect("/login")
    return None


@app.get("/login")
def login_page():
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
    return jsonify({"ok": True})


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify({"ok": True})


def _user(conn, uid):
    r = conn.execute("SELECT id, username, display_name, is_admin FROM users WHERE id = ?", (uid,)).fetchone()
    return dict(r) if r else None


@app.get("/api/me")
def get_me():
    return jsonify(_user(db.get_db(), me()))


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
    return jsonify(_trip_out(conn, member_of(tid)))


@app.delete("/api/trips/<int:tid>")
def delete_trip(tid):
    t = need_trip(tid)
    if t["created_by"] != me() and not g.admin:
        return bad("Only the person who made the trip can delete it.", 403)
    conn = db.get_db()
    conn.execute("DELETE FROM trips WHERE id = ?", (tid,))
    conn.commit()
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
    for k, n in (("city", 60), ("notes", 1000)):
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
    return {"total": round(total, 2), "my_share": round(share.get(me(), 0), 2), "paid": {u: round(v, 2) for u, v in paid.items()},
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
