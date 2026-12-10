"""SQLite database: schema, connection and seed data."""
import os
import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'operator')),
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS rooms (
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    price REAL NOT NULL DEFAULT 0,          -- ფასი ერთ ღამეზე
    meal_price REAL NOT NULL DEFAULT 0,     -- კვების ფასი ერთ ადამიანზე ერთ ღამეზე
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    check_in TEXT NOT NULL,                 -- YYYY-MM-DD
    check_out TEXT NOT NULL,                -- YYYY-MM-DD
    price REAL NOT NULL DEFAULT 0,          -- ღამის ფასი დაჯავშნის მომენტში
    meal_price REAL NOT NULL DEFAULT 0,
    meals INTEGER NOT NULL DEFAULT 0,       -- კვებით არის თუ არა
    people INTEGER NOT NULL DEFAULT 1,      -- ადამიანების რაოდენობა
    has_car INTEGER NOT NULL DEFAULT 0,
    car_plate TEXT NOT NULL DEFAULT '',
    deposit REAL NOT NULL DEFAULT 0,        -- გარანტია
    discount REAL NOT NULL DEFAULT 0,       -- ფასდაკლება (₾)
    total_paid INTEGER NOT NULL DEFAULT 0,
    deposit_paid INTEGER NOT NULL DEFAULT 0,
    remaining_paid INTEGER NOT NULL DEFAULT 0,
    plans_extend INTEGER NOT NULL DEFAULT 0, -- გაგრძელებას აპირებს
    group_name TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled')),
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_bookings_room_dates ON bookings(room_id, check_in, check_out);
CREATE INDEX IF NOT EXISTS idx_bookings_group ON bookings(group_name);

CREATE TABLE IF NOT EXISTS guests (
    id INTEGER PRIMARY KEY,
    booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
    first_name TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    personal_id TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_guests_booking ON guests(booking_id);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL DEFAULT (datetime('now')),   -- UTC
    user_id INTEGER,
    username TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,                       -- მოქმედება (ქართულად)
    entity TEXT NOT NULL DEFAULT '',            -- booking / room / user / system
    entity_id INTEGER,
    details TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_at ON audit_log(at);
"""

# ძველ ბაზაზე ახალი სვეტების დამატება (table, column, definition)
MIGRATIONS = [
    ("bookings", "discount", "REAL NOT NULL DEFAULT 0"),
]

INITIAL_ROOMS = 52


def get_db():
    if "db" not in g:
        path = current_app.config["DATABASE"]
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        g.db = sqlite3.connect(path)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript(SCHEMA)
    for table, column, definition in MIGRATIONS:
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    count = db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
    if count == 0:
        db.executemany(
            "INSERT INTO rooms (name, sort_order) VALUES (?, ?)",
            [(f"ნომერი {i}", i) for i in range(1, INITIAL_ROOMS + 1)],
        )
    db.commit()
