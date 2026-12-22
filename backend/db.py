"""SQLite storage for Tabi. One file, created on first run."""
import os
import sqlite3

from flask import g

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.getenv("TABI_DB") or os.path.join(HERE, "tabi.db")
RECEIPT_DIR = os.getenv("TABI_RECEIPTS") or os.path.join(HERE, "receipts")
PHOTO_DIR = os.getenv("TABI_PHOTOS") or os.path.join(HERE, "photos")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    password_hash TEXT,
    is_admin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invites (
    code TEXT PRIMARY KEY,
    trip_id INTEGER,               -- the trip they're invited to
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    start_date TEXT,
    end_date TEXT,
    home_currency TEXT NOT NULL DEFAULT 'GBP',
    local_currency TEXT NOT NULL DEFAULT 'GBP',
    fx_manual REAL,                -- 1 home = this many local, if set by hand
    notes TEXT,
    link_savings INTEGER NOT NULL DEFAULT 0,  -- show the owner's Yotei savings goal
    emoji TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS members (
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (trip_id, user_id)
);

CREATE TABLE IF NOT EXISTS days (
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    city TEXT,
    notes TEXT,
    PRIMARY KEY (trip_id, date)
);

CREATE TABLE IF NOT EXISTS places (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    city TEXT,
    kind TEXT NOT NULL DEFAULT 'sight',   -- sight | food | activity | stay | other
    must INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    link TEXT,
    lat REAL,
    lon REAL,
    date TEXT,                            -- the day it's planned for
    time TEXT,
    done INTEGER NOT NULL DEFAULT 0,
    cost REAL,                            -- rough cost each, in the trip's local currency
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS votes (
    place_id INTEGER NOT NULL REFERENCES places(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (place_id, user_id)
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'other',   -- flight | train | stay | ticket | visa | insurance | other
    title TEXT NOT NULL,
    starts TEXT,                          -- YYYY-MM-DDTHH:MM
    ends TEXT,
    ref TEXT,                             -- confirmation number
    place TEXT,
    notes TEXT,
    status TEXT NOT NULL DEFAULT 'booked', -- idea | booked
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    amount REAL NOT NULL,
    currency TEXT NOT NULL,
    paid_by INTEGER NOT NULL REFERENCES users(id),
    split TEXT NOT NULL,                  -- JSON list of user ids sharing it equally
    date TEXT,
    category TEXT NOT NULL DEFAULT 'other',
    booking_id INTEGER REFERENCES bookings(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

-- Money paid back between travellers ("Jack paid me back"), either for one cost or to square up.
CREATE TABLE IF NOT EXISTS settlements (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    from_user INTEGER NOT NULL REFERENCES users(id),
    to_user INTEGER NOT NULL REFERENCES users(id),
    amount REAL NOT NULL,
    currency TEXT NOT NULL,
    expense_id INTEGER REFERENCES expenses(id) ON DELETE CASCADE,
    note TEXT,
    date TEXT,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    who INTEGER REFERENCES users(id) ON DELETE SET NULL,
    due TEXT,
    position INTEGER NOT NULL DEFAULT 0
);

-- Each person's own packing list for a trip (unlike to-dos, which the whole trip shares).
CREATE TABLE IF NOT EXISTS packing (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    packed INTEGER NOT NULL DEFAULT 0,
    why TEXT,
    position INTEGER NOT NULL DEFAULT 0
);
-- When Tabi filled someone's list by itself, so things they delete don't come back.
CREATE TABLE IF NOT EXISTS packing_filled (
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    filled_at TEXT,
    weather_at TEXT,
    PRIMARY KEY (trip_id, user_id)
);

-- Cards to show people: a phrase or a place's name and address in the local language.
CREATE TABLE IF NOT EXISTS phrases (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    english TEXT NOT NULL,
    local TEXT NOT NULL,
    note TEXT,
    position INTEGER NOT NULL DEFAULT 0
);

-- The travel diary: a few lines and photos per person per day.
CREATE TABLE IF NOT EXISTS diary (
    id INTEGER PRIMARY KEY,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    text TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (trip_id, user_id, date)
);

CREATE TABLE IF NOT EXISTS diary_photos (
    id INTEGER PRIMARY KEY,
    diary_id INTEGER NOT NULL REFERENCES diary(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    caption TEXT,
    created_at TEXT NOT NULL
);

-- Per-person settings (e.g. their ntfy topic) and which reminders have been sent.
CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    value TEXT,
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS notified (
    key TEXT PRIMARY KEY,
    at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


MIGRATIONS = [
    ("expenses", "payers", "TEXT"),   # JSON {user id: amount} when more than one person paid
    ("expenses", "shares", "TEXT"),   # JSON {user id: amount} when it isn't split equally
    ("expenses", "items", "TEXT"),    # JSON [{name, price, people: [user ids]}] when split by what each person had
    ("expenses", "receipt", "TEXT"),  # photo of the receipt (file name in receipts/)
    ("trips", "daily_budget", "REAL"),    # each person's spending budget per day, in the local currency
    ("trips", "cal_token", "TEXT"),       # private key in the trip's calendar link
    ("places", "local_name", "TEXT"),     # the name in the local language, for showing people
    ("places", "local_address", "TEXT"),
    ("days", "lat", "REAL"),              # where the day's city is, for its weather
    ("days", "lon", "REAL"),
]


def connect(path=None):
    conn = sqlite3.connect(path or DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    os.makedirs(RECEIPT_DIR, exist_ok=True)
    os.makedirs(PHOTO_DIR, exist_ok=True)
    conn = connect()
    conn.executescript(SCHEMA)
    for table, col, kind in MIGRATIONS:
        if col not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
    if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        conn.execute("INSERT INTO users (id, username, display_name, is_admin, created_at) "
                     "VALUES (1, 'me', 'Me', 1, datetime('now'))")
    conn.commit()
    conn.close()


def rows(cursor):
    return [dict(r) for r in cursor.fetchall()]
