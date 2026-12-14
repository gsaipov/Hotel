"""საოჯახო სასტუმროს ნომრების აღრიცხვა — Flask აპლიკაცია."""
import csv
import io
import os
import secrets
from datetime import date, datetime, timedelta
from functools import wraps
from zoneinfo import ZoneInfo

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import db as dbm
import reports as rep
from db import get_db

TZ = ZoneInfo(os.environ.get("HOTEL_TZ", "Asia/Tbilisi"))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

ROLE_NAMES = {"admin": "ადმინისტრატორი", "operator": "ოპერატორი"}
MONTHS = ["იანვარი", "თებერვალი", "მარტი", "აპრილი", "მაისი", "ივნისი", "ივლისი",
          "აგვისტო", "სექტემბერი", "ოქტომბერი", "ნოემბერი", "დეკემბერი"]


# ---------------------------------------------------------------- helpers

def today():
    return datetime.now(TZ).date()


def parse_date(value):
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def parse_money(value, default=0.0):
    value = (value or "").strip().replace(",", ".").replace(" ", "")
    if value == "":
        return default
    try:
        number = round(float(value), 2)
    except ValueError:
        return None
    return number if number >= 0 else None


def parse_int(value, default=0):
    try:
        return int((value or "").strip() or default)
    except ValueError:
        return None


def money(value):
    value = value or 0
    text = f"{value:,.2f}".replace(",", " ")
    if text.endswith(".00"):
        text = text[:-3]
    return f"{text} ₾"


def plain_num(value):
    """120.0 -> '120', 12.5 -> '12.5', '' stays ''."""
    if value in (None, ""):
        return ""
    try:
        return f"{float(value):.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return value


def fmt_date(value):
    d = parse_date(value) if isinstance(value, str) else value
    return d.strftime("%d.%m.%Y") if d else ""


def calc(b):
    """Return computed amounts for a booking row/dict.

    გაუქმებულ ჯავშანზე გადახდილი გარანტია შემოსავლად რჩება, დანარჩენი არ ითვლება.
    """
    ci, co = parse_date(b["check_in"]), parse_date(b["check_out"])
    nights = max((co - ci).days, 0) if ci and co else 0
    deposit = b["deposit"] or 0
    if b.get("status") == "cancelled":
        kept = round(deposit if (b["deposit_paid"] or b["total_paid"]) else 0, 2)
        return {"nights": nights, "room_total": 0.0, "meal_total": 0.0, "subtotal": 0.0,
                "total": kept, "remaining": 0.0, "received": kept, "unpaid": 0.0, "kept_deposit": kept}
    room_total = round(nights * (b["price"] or 0), 2)
    meal_total = round(nights * (b["people"] or 0) * (b["meal_price"] or 0), 2) if b["meals"] else 0.0
    subtotal = round(room_total + meal_total, 2)
    total = round(max(subtotal - (b.get("discount") or 0), 0), 2)
    remaining = round(total - deposit, 2)
    if b["total_paid"]:
        received = total
    else:
        received = (deposit if b["deposit_paid"] else 0) + (remaining if b["remaining_paid"] else 0)
    received = round(received, 2)
    return {
        "nights": nights,
        "room_total": room_total,
        "meal_total": meal_total,
        "subtotal": subtotal,
        "total": total,
        "remaining": remaining,
        "received": received,
        "unpaid": round(total - received, 2),
        "kept_deposit": 0.0,
    }


def enrich(rows):
    """Turn booking rows into dicts with computed amounts and guests."""
    rows = [dict(r) for r in rows]
    if not rows:
        return rows
    ids = [r["id"] for r in rows]
    guests = {}
    placeholders = ",".join("?" * len(ids))
    for gr in get_db().execute(
            f"SELECT * FROM guests WHERE booking_id IN ({placeholders}) ORDER BY id", ids):
        guests.setdefault(gr["booking_id"], []).append(dict(gr))
    for r in rows:
        r.update(calc(r))
        r["guests"] = guests.get(r["id"], [])
    return rows


def sum_rows(rows):
    keys = ["nights", "room_total", "meal_total", "total", "deposit", "received", "unpaid"]
    totals = {k: round(sum(r[k] or 0 for r in rows), 2) for k in keys}
    totals["people"] = sum(r["people"] or 0 for r in rows)
    totals["count"] = len(rows)
    return totals


def find_conflicts(room_id, check_in, check_out, exclude_id=None):
    return get_db().execute(
        """SELECT * FROM bookings WHERE room_id = ? AND status = 'active'
           AND check_in < ? AND check_out > ? AND id != ?""",
        (room_id, check_out.isoformat(), check_in.isoformat(), exclude_id or 0),
    ).fetchall()


def room_availability(check_in, check_out, exclude_id=None):
    """Status of every active room for a stay [check_in, check_out).

    free           - nobody there and nobody leaves on check_in day
    freeing        - previous guest leaves on check_in day
    freeing_extend - previous guest leaves on check_in day but plans to extend
    busy           - overlapping booking
    """
    db = get_db()
    ci, co = check_in.isoformat(), check_out.isoformat()
    rows = enrich(db.execute(
        """SELECT * FROM bookings WHERE status = 'active' AND check_in < ? AND check_out >= ?
           AND id != ? ORDER BY check_in""", (co, ci, exclude_id or 0)).fetchall())
    by_room = {}
    for b in rows:
        by_room.setdefault(b["room_id"], []).append(b)
    result = []
    for room in db.execute("SELECT * FROM rooms WHERE active = 1 ORDER BY sort_order, id"):
        bs = by_room.get(room["id"], [])
        busy = [b for b in bs if b["check_out"] > ci]
        leaving = [b for b in bs if b["check_out"] == ci]
        who = None
        if busy:
            state, b = "busy", busy[0]
            who = b
        elif leaving:
            b = leaving[0]
            state = "freeing_extend" if b["plans_extend"] else "freeing"
            who = b
        else:
            state = "free"
        item = {"id": room["id"], "name": room["name"], "price": room["price"],
                "meal_price": room["meal_price"], "state": state}
        if who:
            names = ", ".join(f"{x['first_name']} {x['last_name']}".strip() for x in who["guests"])
            phone = next((x["phone"] for x in who["guests"] if x["phone"]), "")
            item.update(booking_id=who["id"], guest=names or who["group_name"] or "", phone=phone,
                        group=who["group_name"], from_date=fmt_date(who["check_in"]),
                        until=fmt_date(who["check_out"]))
        result.append(item)
    return result


# ---------------------------------------------------------------- audit log

FIELD_LABELS = {
    "room_id": "ნომერი", "check_in": "ჩამოსვლა", "check_out": "წასვლა", "price": "ღამის ფასი",
    "meal_price": "კვების ფასი", "meals": "კვება", "people": "ადამიანები", "has_car": "მანქანა",
    "car_plate": "მანქანის ნომერი", "deposit": "გარანტია", "discount": "ფასდაკლება",
    "total_paid": "ჯამი გადახდილია", "deposit_paid": "გარანტია გადახდილია",
    "remaining_paid": "დარჩენილი გადახდილია", "plans_extend": "გაგრძელებას აპირებს",
    "group_name": "ჯგუფი", "notes": "შენიშვნა", "name": "სახელი", "active": "აქტიური",
    "username": "მომხმარებელი", "full_name": "სახელი და გვარი", "role": "როლი", "guests": "სტუმრები",
}


def _show(field, value):
    if field in ("meals", "has_car", "total_paid", "deposit_paid", "remaining_paid", "plans_extend", "active"):
        return "კი" if value else "არა"
    if field == "room_id":
        r = get_db().execute("SELECT name FROM rooms WHERE id = ?", (value,)).fetchone()
        return r["name"] if r else str(value)
    if field == "role":
        return ROLE_NAMES.get(value, value)
    if isinstance(value, float):
        return plain_num(value)
    return "" if value is None else str(value)


def diff_text(old, new, fields):
    parts = []
    for f in fields:
        a, b = old.get(f), new.get(f)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            same = abs(float(a) - float(b)) < 0.005
        else:
            same = (a or "") == (b or "")
        if not same:
            parts.append(f"{FIELD_LABELS.get(f, f)}: {_show(f, a) or '—'} → {_show(f, b) or '—'}")
    return "; ".join(parts)


def audit(action, entity="", entity_id=None, details="", user=None, username=None):
    """Write one audit row. The caller commits."""
    u = user if user is not None else current_user()
    get_db().execute(
        "INSERT INTO audit_log (user_id, username, action, entity, entity_id, details) VALUES (?, ?, ?, ?, ?, ?)",
        (u["id"] if u else None, username or (u["username"] if u else ""), action, entity, entity_id, details))


# ---------------------------------------------------------------- backups

BACKUP_KEEP_DAYS = 30


def backup_dir():
    return os.path.join(os.path.dirname(os.path.abspath(current_app_config()["DATABASE"])), "backups")


def current_app_config():
    from flask import current_app
    return current_app.config


def ensure_daily_backup():
    """Once a day copy the database to data/backups/hotel-YYYY-MM-DD.db and keep the last 30."""
    cfg = current_app_config()
    key = today().isoformat()
    if cfg.get("_last_backup") == key:
        return
    folder = backup_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"hotel-{key}.db")
    if not os.path.exists(path):
        import sqlite3
        src = sqlite3.connect(cfg["DATABASE"])
        dst = sqlite3.connect(path)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        files = sorted(f for f in os.listdir(folder) if f.startswith("hotel-") and f.endswith(".db"))
        for old in files[:-BACKUP_KEEP_DAYS]:
            os.remove(os.path.join(folder, old))
    cfg["_last_backup"] = key


def sql_dump():
    return "\n".join(get_db().iterdump()) + "\n"


def guest_list(guests):
    return ", ".join(f"{x['first_name']} {x['last_name']}".strip() for x in guests if x["first_name"] or x["last_name"])


def booking_summary(v, guests):
    text = f"{_show('room_id', v['room_id'])}, {fmt_date(v['check_in'])} – {fmt_date(v['check_out'])}"
    if v.get("group_name"):
        text += f", ჯგუფი: {v['group_name']}"
    if guests:
        text += f", სტუმრები: {guest_list(guests)}"
    return text


def group_names():
    return [r[0] for r in get_db().execute(
        "SELECT DISTINCT group_name FROM bookings WHERE group_name != '' ORDER BY group_name")]


def current_user():
    return g.get("user")


def is_admin():
    u = current_user()
    return bool(u and u["role"] == "admin")


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not is_admin():
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def load_secret_key(instance_dir):
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    path = os.path.join(instance_dir, "secret_key")
    os.makedirs(instance_dir, exist_ok=True)
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


# ---------------------------------------------------------------- app

def create_app(config=None):
    app = Flask(__name__)
    data_dir = os.environ.get("HOTEL_DATA_DIR", os.path.join(BASE_DIR, "data"))
    app.config.update(
        DATABASE=os.path.join(data_dir, "hotel.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
    )
    if config:
        app.config.update(config)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = load_secret_key(os.path.dirname(app.config["DATABASE"]))

    app.teardown_appcontext(dbm.close_db)
    with app.app_context():
        dbm.init_db()

    app.jinja_env.filters["money"] = money
    app.jinja_env.filters["d"] = fmt_date
    app.jinja_env.filters["num"] = plain_num

    @app.context_processor
    def inject():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_hex(16)
        return {
            "csrf_token": session["_csrf"],
            "user": current_user(),
            "is_admin": is_admin(),
            "role_names": ROLE_NAMES,
            "today": today(),
        }

    @app.before_request
    def load_user_and_protect():
        g.user = None
        uid = session.get("user_id")
        if uid:
            g.user = get_db().execute(
                "SELECT * FROM users WHERE id = ? AND active = 1", (uid,)).fetchone()
            if g.user is None:
                session.pop("user_id", None)

        if request.method == "POST":
            token = request.form.get("_csrf", "")
            if not token or token != session.get("_csrf"):
                abort(400, "CSRF")

        if request.endpoint in ("static",):
            return None
        try:
            ensure_daily_backup()
        except Exception as exc:  # backup must never break the app
            app.logger.warning("daily backup failed: %s", exc)
        has_users = get_db().execute("SELECT 1 FROM users LIMIT 1").fetchone()
        if not has_users and request.endpoint != "setup":
            return redirect(url_for("setup"))
        if g.user is None and request.endpoint not in ("login", "setup"):
            return redirect(url_for("login", next=request.full_path))
        return None

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("error.html", message="ამ გვერდზე წვდომა მხოლოდ ადმინისტრატორს აქვს."), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", message="გვერდი ვერ მოიძებნა."), 404

    register_routes(app)
    return app


def register_routes(app):

    # ------------------------------------------------------------ auth

    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        db = get_db()
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return redirect(url_for("login"))
        error = None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            full_name = request.form.get("full_name", "").strip()
            password = request.form.get("password", "")
            if not username or len(password) < 6:
                error = "შეიყვანეთ მომხმარებლის სახელი და მინიმუმ 6 სიმბოლოიანი პაროლი."
            elif password != request.form.get("password2", ""):
                error = "პაროლები არ ემთხვევა."
            else:
                cur = db.execute(
                    "INSERT INTO users (username, full_name, password_hash, role) VALUES (?, ?, ?, 'admin')",
                    (username, full_name, generate_password_hash(password)))
                audit("ადმინისტრატორის შექმნა (პირველი გაშვება)", "user", cur.lastrowid,
                      user={"id": cur.lastrowid, "username": username})
                db.commit()
                session.clear()
                session["user_id"] = cur.lastrowid
                session.permanent = True
                flash("ადმინისტრატორი შეიქმნა. კეთილი იყოს თქვენი მობრძანება!", "ok")
                return redirect(url_for("dashboard"))
        return render_template("setup.html", error=error)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            u = get_db().execute(
                "SELECT * FROM users WHERE username = ? AND active = 1", (username,)).fetchone()
            if u and check_password_hash(u["password_hash"], password):
                audit("შესვლა", "user", u["id"], user=u)
                get_db().commit()
                csrf = session.get("_csrf")
                session.clear()
                session["_csrf"] = csrf or secrets.token_hex(16)
                session["user_id"] = u["id"]
                session.permanent = True
                nxt = request.args.get("next", "")
                if not nxt.startswith("/") or nxt.startswith("//"):
                    nxt = url_for("dashboard")
                return redirect(nxt)
            audit("წარუმატებელი შესვლა", "user", None, username=username or "?")
            get_db().commit()
            error = "მომხმარებლის სახელი ან პაროლი არასწორია."
        return render_template("login.html", error=error)

    @app.route("/logout", methods=["POST"])
    def logout():
        if current_user():
            audit("გასვლა", "user", current_user()["id"])
            get_db().commit()
        session.clear()
        return redirect(url_for("login"))

    @app.route("/account/password", methods=["GET", "POST"])
    def change_password():
        error = None
        if request.method == "POST":
            u = current_user()
            if not check_password_hash(u["password_hash"], request.form.get("old", "")):
                error = "ძველი პაროლი არასწორია."
            elif len(request.form.get("new", "")) < 6:
                error = "ახალი პაროლი უნდა იყოს მინიმუმ 6 სიმბოლო."
            elif request.form.get("new") != request.form.get("new2"):
                error = "პაროლები არ ემთხვევა."
            else:
                get_db().execute("UPDATE users SET password_hash = ? WHERE id = ?",
                                 (generate_password_hash(request.form["new"]), u["id"]))
                audit("საკუთარი პაროლის შეცვლა", "user", u["id"])
                get_db().commit()
                flash("პაროლი შეიცვალა.", "ok")
                return redirect(url_for("dashboard"))
        return render_template("password.html", error=error)

    # ------------------------------------------------------------ dashboard

    @app.route("/")
    def dashboard():
        day = parse_date(request.args.get("date")) or today()
        db = get_db()
        rooms = db.execute("SELECT * FROM rooms WHERE active = 1 ORDER BY sort_order, id").fetchall()
        iso = day.isoformat()
        rows = enrich(db.execute(
            """SELECT b.*, r.name AS room_name FROM bookings b JOIN rooms r ON r.id = b.room_id
               WHERE b.status = 'active' AND b.check_in <= ? AND b.check_out >= ?""",
            (iso, iso)).fetchall())
        staying = {r["room_id"]: r for r in rows if r["check_in"] <= iso < r["check_out"]}
        arriving = [r for r in rows if r["check_in"] == iso]
        departing = [r for r in rows if r["check_out"] == iso]
        departing_rooms = {r["room_id"] for r in departing}

        cards = []
        for room in rooms:
            b = staying.get(room["id"])
            if b is None:
                state = "free"
            elif b["check_in"] == iso:
                state = "arriving"
            else:
                state = "occupied"
            cards.append({"room": room, "booking": b, "state": state,
                          "departing": room["id"] in departing_rooms})

        occupied = list(staying.values())
        stats = {
            "rooms": len(rooms),
            "occupied": len(occupied),
            "free": len(rooms) - len(occupied),
            "arriving": len(arriving),
            "departing": len(departing),
            "people": sum(b["people"] for b in occupied),
            "meals": sum(b["people"] for b in occupied if b["meals"]),
            "cars": sum(1 for b in occupied if b["has_car"]),
            "extend": sum(1 for b in occupied if b["plans_extend"]),
        }

        # თვის შემოსავალი: ჯავშნები, რომელთა ჩამოსვლის თარიღი ამ თვეშია
        month_start = day.replace(day=1)
        month_end = (month_start + timedelta(days=32)).replace(day=1)
        month_rows = enrich(db.execute(
            "SELECT * FROM bookings WHERE check_in >= ? AND check_in < ?",
            (month_start.isoformat(), month_end.isoformat())).fetchall())
        month = sum_rows(month_rows)
        month["name"] = f"{MONTHS[day.month - 1]} {day.year}"

        return render_template("dashboard.html", day=day, cards=cards, stats=stats,
                               arriving=arriving, departing=departing, month=month,
                               prev_day=day - timedelta(days=1), next_day=day + timedelta(days=1))

    # ------------------------------------------------------------ rooms

    @app.route("/rooms")
    def rooms():
        db = get_db()
        iso = today().isoformat()
        rows = db.execute(
            """SELECT r.*,
                 (SELECT COUNT(*) FROM bookings b WHERE b.room_id = r.id AND b.status = 'active'
                   AND b.check_in <= ? AND b.check_out > ?) AS busy,
                 (SELECT COUNT(*) FROM bookings b WHERE b.room_id = r.id) AS booking_count
               FROM rooms r ORDER BY r.active DESC, r.sort_order, r.id""", (iso, iso)).fetchall()
        return render_template("rooms.html", rooms=rows)

    def next_room_name():
        db = get_db()
        n = db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0] + 1
        while db.execute("SELECT 1 FROM rooms WHERE name = ?", (f"ნომერი {n}",)).fetchone():
            n += 1
        return f"ნომერი {n}"

    @app.route("/rooms/new", methods=["GET", "POST"])
    @app.route("/rooms/<int:room_id>/edit", methods=["GET", "POST"])
    @admin_required
    def room_form(room_id=None):
        db = get_db()
        room = None
        if room_id:
            room = db.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
            if room is None:
                abort(404)
        form = dict(room) if room else {
            "name": next_room_name(), "price": "", "meal_price": "", "active": 1}
        error = None
        if request.method == "POST":
            form = {
                "name": request.form.get("name", "").strip(),
                "price": request.form.get("price", ""),
                "meal_price": request.form.get("meal_price", ""),
                "active": 1 if request.form.get("active") else 0,
            }
            price = parse_money(form["price"])
            meal_price = parse_money(form["meal_price"])
            dup = db.execute("SELECT 1 FROM rooms WHERE name = ? AND id != ?",
                             (form["name"], room_id or 0)).fetchone()
            if not form["name"]:
                error = "შეიყვანეთ ნომრის სახელი."
            elif dup:
                error = "ასეთი სახელით ნომერი უკვე არსებობს."
            elif price is None or meal_price is None:
                error = "ფასი უნდა იყოს დადებითი რიცხვი."
            else:
                if room:
                    db.execute("UPDATE rooms SET name = ?, price = ?, meal_price = ?, active = ? WHERE id = ?",
                               (form["name"], price, meal_price, form["active"], room_id))
                    audit("ნომრის შეცვლა", "room", room_id, f"{room['name']}: " + diff_text(
                        dict(room), {"name": form["name"], "price": price, "meal_price": meal_price,
                                     "active": form["active"]}, ("name", "price", "meal_price", "active")))
                    flash("ნომერი განახლდა.", "ok")
                else:
                    order = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM rooms").fetchone()[0]
                    cur = db.execute("INSERT INTO rooms (name, price, meal_price, active, sort_order) VALUES (?, ?, ?, ?, ?)",
                                     (form["name"], price, meal_price, form["active"], order))
                    audit("ნომრის დამატება", "room", cur.lastrowid,
                          f"{form['name']}, ფასი {plain_num(price)}, კვება {plain_num(meal_price)}")
                    flash("ნომერი დაემატა.", "ok")
                db.commit()
                return redirect(url_for("rooms"))
        return render_template("room_form.html", room=room, form=form, error=error)

    @app.route("/rooms/bulk-price", methods=["POST"])
    @admin_required
    def rooms_bulk_price():
        price = parse_money(request.form.get("price"), default=None)
        meal_price = parse_money(request.form.get("meal_price"), default=None)
        db = get_db()
        if price is not None:
            db.execute("UPDATE rooms SET price = ? WHERE active = 1", (price,))
        if meal_price is not None:
            db.execute("UPDATE rooms SET meal_price = ? WHERE active = 1", (meal_price,))
        if price is not None or meal_price is not None:
            audit("ყველა ნომრის ფასის შეცვლა", "room", None,
                  f"ღამის ფასი: {plain_num(price) if price is not None else 'უცვლელი'}; "
                  f"კვების ფასი: {plain_num(meal_price) if meal_price is not None else 'უცვლელი'}")
        db.commit()
        if price is None and meal_price is None:
            flash("ფასი არ შეიცვალა: შეიყვანეთ რიცხვი.", "error")
        else:
            flash("ყველა აქტიური ნომრის ფასი განახლდა. არსებული ჯავშნების ფასი არ იცვლება.", "ok")
        return redirect(url_for("rooms"))

    @app.route("/rooms/<int:room_id>")
    def room_detail(room_id):
        db = get_db()
        room = db.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        if room is None:
            abort(404)
        rows = enrich(db.execute(
            "SELECT b.*, ? AS room_name FROM bookings b WHERE room_id = ? ORDER BY check_in DESC",
            (room["name"], room_id)).fetchall())
        return render_template("room_detail.html", room=room, bookings=rows)

    # ------------------------------------------------------------ bookings

    @app.route("/bookings")
    def bookings():
        f = {k: request.args.get(k, "").strip() for k in
             ("q", "group", "room_id", "date_from", "date_to", "status")}
        if not f["status"]:
            f["status"] = "upcoming"
        where, params = [], []
        iso = today().isoformat()
        if f["status"] == "cancelled":
            where.append("b.status = 'cancelled'")
        else:
            where.append("b.status = 'active'")
            if f["status"] == "upcoming":
                where.append("b.check_out > ?"); params.append(iso)
            elif f["status"] == "current":
                where.append("b.check_in <= ? AND b.check_out > ?"); params += [iso, iso]
            elif f["status"] == "future":
                where.append("b.check_in > ?"); params.append(iso)
            elif f["status"] == "past":
                where.append("b.check_out <= ?"); params.append(iso)
        if f["group"]:
            where.append("b.group_name = ?"); params.append(f["group"])
        if f["room_id"]:
            where.append("b.room_id = ?"); params.append(f["room_id"])
        if parse_date(f["date_from"]):
            where.append("b.check_out > ?"); params.append(f["date_from"])
        if parse_date(f["date_to"]):
            where.append("b.check_in <= ?"); params.append(f["date_to"])
        if f["q"]:
            like = f"%{f['q']}%"
            where.append("""(b.group_name LIKE ? OR b.car_plate LIKE ? OR b.notes LIKE ? OR EXISTS (
                SELECT 1 FROM guests gu WHERE gu.booking_id = b.id AND (
                  gu.first_name LIKE ? OR gu.last_name LIKE ? OR gu.personal_id LIKE ? OR gu.phone LIKE ?
                  OR (gu.first_name || ' ' || gu.last_name) LIKE ?)))""")
            params += [like] * 8
        order = "DESC" if f["status"] in ("past", "cancelled", "all") else "ASC"
        rows = enrich(get_db().execute(
            f"""SELECT b.*, r.name AS room_name FROM bookings b JOIN rooms r ON r.id = b.room_id
                WHERE {' AND '.join(where)} ORDER BY b.check_in {order}, r.sort_order LIMIT 500""",
            params).fetchall())
        rooms_list = get_db().execute("SELECT id, name FROM rooms ORDER BY sort_order, id").fetchall()
        return render_template("bookings.html", bookings=rows, f=f, rooms=rooms_list,
                               groups=group_names(), totals=sum_rows(rows))

    @app.route("/bookings/<int:booking_id>")
    def booking_detail(booking_id):
        row = get_db().execute(
            """SELECT b.*, r.name AS room_name, u.full_name AS creator, u.username AS creator_login
               FROM bookings b JOIN rooms r ON r.id = b.room_id LEFT JOIN users u ON u.id = b.created_by
               WHERE b.id = ?""", (booking_id,)).fetchone()
        if row is None:
            abort(404)
        return render_template("booking_detail.html", b=enrich([row])[0])

    def read_booking_form():
        form = {k: request.form.get(k, "").strip() for k in
                ("room_id", "check_in", "check_out", "price", "meal_price", "people",
                 "car_plate", "deposit", "discount", "group_name", "notes")}
        for k in ("meals", "has_car", "total_paid", "deposit_paid", "remaining_paid"):
            form[k] = 1 if request.form.get(k) else 0
        # required yes/no answer: "1" = yes, "0" = no, anything else = not answered
        form["plans_extend"] = {"1": 1, "0": 0}.get(request.form.get("plans_extend", "").strip())
        firsts = request.form.getlist("guest_first")
        lasts = request.form.getlist("guest_last")
        pids = request.form.getlist("guest_pid")
        phones = request.form.getlist("guest_phone")
        guests = []
        for i in range(len(firsts)):
            gst = {
                "first_name": firsts[i].strip(),
                "last_name": (lasts[i] if i < len(lasts) else "").strip(),
                "personal_id": (pids[i] if i < len(pids) else "").strip(),
                "phone": (phones[i] if i < len(phones) else "").strip(),
            }
            if any(gst.values()):
                guests.append(gst)
        form["guests"] = guests
        form["extra_rooms"] = [int(x) for x in request.form.getlist("extra_rooms") if x.isdigit()]
        return form

    def validate_booking(form, existing=None):
        """Return (error, values)."""
        db = get_db()
        room = db.execute("SELECT * FROM rooms WHERE id = ?", (parse_int(form["room_id"]) or 0,)).fetchone()
        if room is None:
            return "აირჩიეთ ნომერი.", None
        ci, co = parse_date(form["check_in"]), parse_date(form["check_out"])
        if not ci or not co:
            return "შეიყვანეთ ჩამოსვლის და წასვლის თარიღები.", None
        if co <= ci:
            return "წასვლის თარიღი უნდა იყოს ჩამოსვლის თარიღის შემდეგ.", None
        people = parse_int(form["people"], default=1)
        if people is None or people < 0:
            return "ადამიანების რაოდენობა უნდა იყოს მთელი რიცხვი.", None
        if form["meals"] and people < 1:
            return "კვებისთვის მიუთითეთ ადამიანების რაოდენობა.", None
        if form["deposit"] == "":
            return "შეიყვანეთ გარანტიის თანხა (სავალდებულოა).", None
        deposit = parse_money(form["deposit"])
        if deposit is None:
            return "გარანტიის თანხა უნდა იყოს დადებითი რიცხვი.", None
        if form["plans_extend"] is None:
            return "მიუთითეთ, აპირებს თუ არა სტუმარი გაგრძელებას (სავალდებულოა).", None
        discount = parse_money(form.get("discount", ""))
        if discount is None:
            return "ფასდაკლება უნდა იყოს დადებითი რიცხვი.", None

        if is_admin():
            price = parse_money(form["price"], default=room["price"])
            meal_price = parse_money(form["meal_price"], default=room["meal_price"])
            if price is None or meal_price is None:
                return "ფასი უნდა იყოს დადებითი რიცხვი.", None
        elif existing is not None and existing["room_id"] == room["id"]:
            price, meal_price = existing["price"], existing["meal_price"]
        else:
            price, meal_price = room["price"], room["meal_price"]

        conflicts = find_conflicts(room["id"], ci, co, existing["id"] if existing else None)
        if conflicts:
            c = conflicts[0]
            return (f"{room['name']} ამ თარიღებში დაკავებულია "
                    f"({fmt_date(c['check_in'])} – {fmt_date(c['check_out'])})."), None

        values = {
            "room_id": room["id"], "check_in": ci.isoformat(), "check_out": co.isoformat(),
            "price": price, "meal_price": meal_price, "meals": form["meals"], "people": people,
            "has_car": form["has_car"], "car_plate": form["car_plate"] if form["has_car"] else "",
            "deposit": deposit, "discount": discount, "total_paid": form["total_paid"], "deposit_paid": form["deposit_paid"],
            "remaining_paid": form["remaining_paid"], "plans_extend": form["plans_extend"],
            "group_name": form["group_name"], "notes": form["notes"],
        }
        return None, values

    def save_guests(booking_id, guests):
        db = get_db()
        db.execute("DELETE FROM guests WHERE booking_id = ?", (booking_id,))
        db.executemany(
            "INSERT INTO guests (booking_id, first_name, last_name, personal_id, phone) VALUES (?, ?, ?, ?, ?)",
            [(booking_id, x["first_name"], x["last_name"], x["personal_id"], x["phone"]) for x in guests])

    def booking_form_context(form, booking=None, error=None):
        rooms_list = get_db().execute(
            "SELECT * FROM rooms WHERE active = 1 OR id = ? ORDER BY sort_order, id",
            (booking["room_id"] if booking else 0,)).fetchall()
        return render_template("booking_form.html", form=form, booking=booking, error=error,
                               rooms=rooms_list, groups=group_names())

    COLUMNS = ("room_id", "check_in", "check_out", "price", "meal_price", "meals", "people",
               "has_car", "car_plate", "deposit", "discount", "total_paid", "deposit_paid", "remaining_paid",
               "plans_extend", "group_name", "notes")

    @app.route("/bookings/new", methods=["GET", "POST"])
    def booking_new():
        db = get_db()
        if request.method == "POST":
            form = read_booking_form()
            error, values = validate_booking(form)
            extra = []
            if not error:
                ci, co = parse_date(values["check_in"]), parse_date(values["check_out"])
                busy = []
                for rid in form["extra_rooms"]:
                    if rid == values["room_id"]:
                        continue
                    r = db.execute("SELECT * FROM rooms WHERE id = ? AND active = 1", (rid,)).fetchone()
                    if r is None:
                        continue
                    if find_conflicts(rid, ci, co):
                        busy.append(r["name"])
                    extra.append(r)
                if busy:
                    error = "ეს ნომრები ამ თარიღებში დაკავებულია: " + ", ".join(busy)
            if not error:
                cols = ", ".join(COLUMNS)
                marks = ", ".join("?" * len(COLUMNS))
                cur = db.execute(f"INSERT INTO bookings ({cols}, created_by) VALUES ({marks}, ?)",
                                 [values[c] for c in COLUMNS] + [current_user()["id"]])
                first_id = cur.lastrowid
                save_guests(first_id, form["guests"])
                audit("ჯავშნის შექმნა", "booking", first_id, booking_summary(values, form["guests"]))
                for r in extra:
                    v = dict(values, room_id=r["id"], price=r["price"], meal_price=r["meal_price"],
                             car_plate="", has_car=0, discount=0)
                    c2 = db.execute(f"INSERT INTO bookings ({cols}, created_by) VALUES ({marks}, ?)",
                                    [v[c] for c in COLUMNS] + [current_user()["id"]])
                    audit("ჯავშნის შექმნა (ჯგუფური)", "booking", c2.lastrowid, booking_summary(v, []))
                db.commit()
                if extra:
                    flash(f"დაიჯავშნა {len(extra) + 1} ნომერი.", "ok")
                    if values["group_name"]:
                        return redirect(url_for("reports", group=values["group_name"]))
                    return redirect(url_for("bookings"))
                flash("ჯავშანი შეინახა.", "ok")
                return redirect(url_for("booking_detail", booking_id=first_id))
            return booking_form_context(form, error=error)

        room_id = request.args.get("room_id", "")
        ci = parse_date(request.args.get("check_in")) or today()
        room = db.execute("SELECT * FROM rooms WHERE id = ?", (parse_int(room_id) or 0,)).fetchone()
        form = {
            "room_id": room_id, "check_in": ci.isoformat(),
            "check_out": (ci + timedelta(days=1)).isoformat(),
            "price": room["price"] if room else "", "meal_price": room["meal_price"] if room else "",
            "people": "1", "meals": 0, "has_car": 0, "car_plate": "", "deposit": "", "discount": "",
            "total_paid": 0, "deposit_paid": 0, "remaining_paid": 0, "plans_extend": None,
            "group_name": request.args.get("group", ""), "notes": "", "guests": [], "extra_rooms": [],
        }
        return booking_form_context(form)

    @app.route("/bookings/<int:booking_id>/edit", methods=["GET", "POST"])
    def booking_edit(booking_id):
        db = get_db()
        booking = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        if booking is None:
            abort(404)
        if request.method == "POST":
            form = read_booking_form()
            error, values = validate_booking(form, existing=booking)
            if not error:
                sets = ", ".join(f"{c} = ?" for c in COLUMNS)
                db.execute(f"UPDATE bookings SET {sets}, updated_at = datetime('now') WHERE id = ?",
                           [values[c] for c in COLUMNS] + [booking_id])
                old_guests = [dict(x) for x in db.execute(
                    "SELECT first_name, last_name, personal_id, phone FROM guests WHERE booking_id = ? ORDER BY id",
                    (booking_id,))]
                save_guests(booking_id, form["guests"])
                changes = diff_text(dict(booking), values, COLUMNS)
                if old_guests != form["guests"]:
                    changes = "; ".join(filter(None, [changes, "სტუმრები: " + (guest_list(old_guests) or "—")
                                                      + " → " + (guest_list(form["guests"]) or "—")]))
                audit("ჯავშნის შეცვლა", "booking", booking_id, changes or "ცვლილება არ ყოფილა")
                db.commit()
                flash("ჯავშანი განახლდა.", "ok")
                return redirect(url_for("booking_detail", booking_id=booking_id))
            return booking_form_context(form, booking=booking, error=error)
        form = dict(booking)
        form["guests"] = [dict(x) for x in db.execute(
            "SELECT * FROM guests WHERE booking_id = ? ORDER BY id", (booking_id,))]
        form["extra_rooms"] = []
        return booking_form_context(form, booking=booking)

    @app.route("/bookings/<int:booking_id>/status", methods=["POST"])
    def booking_status(booking_id):
        db = get_db()
        booking = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        if booking is None:
            abort(404)
        new = "cancelled" if request.form.get("action") == "cancel" else "active"
        if new == "active" and find_conflicts(booking["room_id"], parse_date(booking["check_in"]),
                                              parse_date(booking["check_out"]), booking_id):
            flash("ჯავშნის აღდგენა შეუძლებელია: ნომერი ამ თარიღებში უკვე დაკავებულია.", "error")
        else:
            db.execute("UPDATE bookings SET status = ?, updated_at = datetime('now') WHERE id = ?",
                       (new, booking_id))
            audit("ჯავშნის გაუქმება" if new == "cancelled" else "ჯავშნის აღდგენა", "booking", booking_id,
                  booking_summary(dict(booking), []))
            db.commit()
            flash("ჯავშანი გაუქმდა." if new == "cancelled" else "ჯავშანი აღდგა.", "ok")
        return redirect(url_for("booking_detail", booking_id=booking_id))

    @app.route("/api/availability")
    def availability():
        ci = parse_date(request.args.get("check_in"))
        co = parse_date(request.args.get("check_out"))
        if not ci or not co or co <= ci:
            return jsonify({"error": "წასვლის თარიღი უნდა იყოს ჩამოსვლის შემდეგ."}), 400
        return jsonify({"rooms": room_availability(ci, co, parse_int(request.args.get("exclude")) or None)})

    @app.route("/bookings/<int:booking_id>/paid", methods=["POST"])
    def booking_paid(booking_id):
        """Quick toggle of a payment checkbox from the list/detail pages."""
        field = request.form.get("field")
        if field not in ("total_paid", "deposit_paid", "remaining_paid", "plans_extend"):
            abort(400)
        db = get_db()
        b = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        if b is None:
            abort(404)
        db.execute(f"UPDATE bookings SET {field} = 1 - {field}, updated_at = datetime('now') WHERE id = ?",
                   (booking_id,))
        audit("ჯავშნის შეცვლა", "booking", booking_id,
              diff_text({field: b[field]}, {field: 1 - b[field]}, (field,)))
        db.commit()
        back = request.form.get("next", "")
        if not back.startswith("/") or back.startswith("//"):
            back = url_for("booking_detail", booking_id=booking_id)
        return redirect(back)

    # ------------------------------------------------------------ reports

    def report_rows():
        f = {k: request.args.get(k, "").strip() for k in ("group", "date_from", "date_to", "room_id")}
        where, params = ["b.status = 'active'"], []
        if f["group"]:
            where.append("b.group_name = ?"); params.append(f["group"])
        if f["room_id"]:
            where.append("b.room_id = ?"); params.append(f["room_id"])
        if parse_date(f["date_from"]):
            where.append("b.check_in >= ?"); params.append(f["date_from"])
        if parse_date(f["date_to"]):
            where.append("b.check_in <= ?"); params.append(f["date_to"])
        rows = enrich(get_db().execute(
            f"""SELECT b.*, r.name AS room_name FROM bookings b JOIN rooms r ON r.id = b.room_id
                WHERE {' AND '.join(where)} ORDER BY b.check_in, r.sort_order""", params).fetchall())
        return f, rows

    @app.route("/reports")
    def reports():
        f, rows = report_rows()
        filtered = any(f.values())
        groups_summary = []
        if not f["group"]:
            by_group = {}
            for r in rows:
                if r["group_name"]:
                    by_group.setdefault(r["group_name"], []).append(r)
            groups_summary = [dict(sum_rows(v), name=k) for k, v in sorted(by_group.items())]
        rooms_list = get_db().execute("SELECT id, name FROM rooms ORDER BY sort_order, id").fetchall()
        return render_template("reports.html", f=f, rows=rows if filtered else [], kinds=rep.KINDS,
                               totals=sum_rows(rows), groups=group_names(), rooms=rooms_list,
                               groups_summary=groups_summary, filtered=filtered)

    @app.route("/reports.xlsx")
    def reports_xlsx():
        f, rows = report_rows()
        totals = sum_rows(rows)
        data = {
            "summary": [("ჯავშნები", totals["count"]), ("ღამეები", totals["nights"]),
                        ("ჯამი", totals["total"]), ("მიღებული", totals["received"]),
                        ("გადასახდელი", totals["unpaid"])],
            "money_summary": {"ჯამი", "მიღებული", "გადასახდელი"},
            "tables": [{
                "title": f"ჯგუფი: {f['group']}" if f["group"] else "ჯავშნები",
                "columns": [("ნომერი", ""), ("ჯგუფი", ""), ("სტუმრები", ""), ("ტელეფონი", ""),
                            ("ჩამოსვლა", "date"), ("წასვლა", "date"), ("ღამე", "num"), ("ადამიანი", "num"),
                            ("კვება", ""), ("ნომრის ჯამი", "money"), ("კვების ჯამი", "money"),
                            ("ფასდაკლება", "money"), ("ჯამი", "money"), ("გარანტია", "money"),
                            ("მიღებული", "money"), ("გადასახდელი", "money"), ("მანქანა", ""), ("გაგრძელება", "")],
                "rows": [{"cells": [
                    r["room_name"], r["group_name"], guest_list(r["guests"]),
                    "; ".join(x["phone"] for x in r["guests"] if x["phone"]),
                    r["check_in"], r["check_out"], r["nights"], r["people"], "კი" if r["meals"] else "არა",
                    r["room_total"], r["meal_total"], r["discount"], r["total"], r["deposit"], r["received"],
                    r["unpaid"], r["car_plate"] if r["has_car"] else "", "კი" if r["plans_extend"] else ""]}
                    for r in rows],
            }],
        }
        period = " – ".join(x for x in (fmt_date(f["date_from"]), fmt_date(f["date_to"])) if x) or "ყველა თარიღი"
        return xlsx_response(rep.to_xlsx("ჯგუფები", period, data), "report-groups.xlsx")

    def report_period(kind=None):
        month = request.args.get("month", "")
        if kind == "calendar" and not request.args.get("date_from"):
            first = parse_date(month + "-01") if month else None
            first = first or today().replace(day=1)
            return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        d_from = parse_date(request.args.get("date_from")) or today()
        d_to = parse_date(request.args.get("date_to")) or (d_from + timedelta(days=6))
        if d_to < d_from:
            d_to = d_from
        if (d_to - d_from).days > 366:
            d_to = d_from + timedelta(days=366)
        return d_from, d_to

    @app.route("/reports/<kind>")
    def period_report(kind):
        if kind not in rep.BUILDERS:
            abort(404)
        d_from, d_to = report_period(kind)
        data = rep.BUILDERS[kind](d_from, d_to)
        if kind == "calendar":
            prev_m = (d_from - timedelta(days=1)).replace(day=1)
            next_m = (d_from + timedelta(days=32)).replace(day=1)
            view = "dates" if request.args.get("view") == "dates" else "rooms"
            return render_template("calendar_report.html", kind=kind, kinds=rep.KINDS, data=data, view=view,
                                   weekdays=["ორ", "სა", "ოთ", "ხუ", "პა", "შა", "კვ"],
                                   title=dict(rep.KINDS)[kind], d_from=d_from, d_to=d_to,
                                   month_name=f"{MONTHS[d_from.month - 1]} {d_from.year}",
                                   prev_m=prev_m.strftime("%Y-%m"), next_m=next_m.strftime("%Y-%m"),
                                   per_page=rep.PRINT_ROOMS_PER_PAGE,
                                   printed_at=datetime.now(TZ).strftime("%d.%m.%Y %H:%M"),
                                   room_pages=[(i, data["rooms"][i:i + rep.PRINT_ROOMS_PER_PAGE])
                                               for i in range(0, len(data["rooms"]), rep.PRINT_ROOMS_PER_PAGE)])
        return render_template("period_report.html", kind=kind, kinds=rep.KINDS, data=data,
                               title=dict(rep.KINDS)[kind], d_from=d_from, d_to=d_to)

    def xlsx_response(content, filename):
        return Response(content, headers={"Content-Disposition": f"attachment; filename={filename}"},
                        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.route("/reports/<kind>.xlsx")
    def period_report_xlsx(kind):
        if kind not in rep.BUILDERS:
            abort(404)
        d_from, d_to = report_period(kind)
        data = rep.BUILDERS[kind](d_from, d_to)
        if kind == "calendar":
            content = rep.calendar_xlsx("თვის ცხრილი", f"{fmt_date(d_from)} – {fmt_date(d_to)}", data,
                                        by_rooms=request.args.get("view") != "dates")
            return xlsx_response(content, f"calendar-{d_from.strftime('%Y-%m')}.xlsx")
        content = rep.to_xlsx(dict(rep.KINDS)[kind], f"{fmt_date(d_from)} – {fmt_date(d_to)}", data)
        return xlsx_response(content, f"report-{kind}-{d_from.isoformat()}.xlsx")

    # ------------------------------------------------------------ users

    @app.route("/users")
    @admin_required
    def users():
        rows = get_db().execute("SELECT * FROM users ORDER BY active DESC, username").fetchall()
        return render_template("users.html", users=rows)

    @app.route("/users/new", methods=["GET", "POST"])
    @app.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
    @admin_required
    def user_form(user_id=None):
        db = get_db()
        u = None
        if user_id:
            u = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if u is None:
                abort(404)
        form = dict(u) if u else {"username": "", "full_name": "", "role": "operator", "active": 1}
        error = None
        if request.method == "POST":
            form = {
                "username": request.form.get("username", "").strip(),
                "full_name": request.form.get("full_name", "").strip(),
                "role": request.form.get("role", "operator"),
                "active": 1 if request.form.get("active") else 0,
            }
            password = request.form.get("password", "")
            dup = db.execute("SELECT 1 FROM users WHERE username = ? AND id != ?",
                             (form["username"], user_id or 0)).fetchone()
            if not form["username"]:
                error = "შეიყვანეთ მომხმარებლის სახელი."
            elif dup:
                error = "ასეთი მომხმარებელი უკვე არსებობს."
            elif form["role"] not in ROLE_NAMES:
                error = "არასწორი როლი."
            elif (not u and len(password) < 6) or (password and len(password) < 6):
                error = "პაროლი უნდა იყოს მინიმუმ 6 სიმბოლო."
            elif u and u["id"] == current_user()["id"] and (form["role"] != "admin" or not form["active"]):
                error = "საკუთარ თავს ადმინისტრატორის უფლებას ან აქტიურობას ვერ მოუხსნით."
            else:
                if u:
                    db.execute("UPDATE users SET username = ?, full_name = ?, role = ?, active = ? WHERE id = ?",
                               (form["username"], form["full_name"], form["role"], form["active"], user_id))
                    changes = diff_text(dict(u), form, ("username", "full_name", "role", "active"))
                    if password:
                        changes = "; ".join(filter(None, [changes, "პაროლი შეიცვალა"]))
                    audit("მომხმარებლის შეცვლა", "user", user_id, f"{u['username']}: {changes or 'ცვლილება არ ყოფილა'}")
                    if password:
                        db.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                                   (generate_password_hash(password), user_id))
                    flash("მომხმარებელი განახლდა.", "ok")
                else:
                    cur = db.execute("INSERT INTO users (username, full_name, password_hash, role, active) VALUES (?, ?, ?, ?, ?)",
                                     (form["username"], form["full_name"], generate_password_hash(password),
                                      form["role"], form["active"]))
                    audit("მომხმარებლის დამატება", "user", cur.lastrowid,
                          f"{form['username']} ({ROLE_NAMES[form['role']]})")
                    flash("მომხმარებელი დაემატა.", "ok")
                db.commit()
                return redirect(url_for("users"))
        return render_template("user_form.html", u=u, form=form, error=error)

    # ------------------------------------------------------------ audit log

    @app.route("/audit")
    @admin_required
    def audit_log():
        f = {k: request.args.get(k, "").strip() for k in ("user_id", "date_from", "date_to", "q", "entity")}
        where, params = ["1 = 1"], []
        if f["user_id"]:
            where.append("user_id = ?"); params.append(f["user_id"])
        if f["entity"]:
            where.append("entity = ?"); params.append(f["entity"])
        # თარიღები ინახება UTC-ში; ფილტრი ადგილობრივი დღის მიხედვით
        offset = datetime.now(TZ).utcoffset() or timedelta(0)
        if parse_date(f["date_from"]):
            start = datetime.combine(parse_date(f["date_from"]), datetime.min.time()) - offset
            where.append("at >= ?"); params.append(start.strftime("%Y-%m-%d %H:%M:%S"))
        if parse_date(f["date_to"]):
            end = datetime.combine(parse_date(f["date_to"]) + timedelta(days=1), datetime.min.time()) - offset
            where.append("at < ?"); params.append(end.strftime("%Y-%m-%d %H:%M:%S"))
        if f["q"]:
            where.append("(action LIKE ? OR details LIKE ? OR username LIKE ?)"); params += [f"%{f['q']}%"] * 3
        rows = get_db().execute(
            f"SELECT * FROM audit_log WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 500", params).fetchall()
        entries = []
        for r in rows:
            e = dict(r)
            at = datetime.strptime(r["at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo("UTC")).astimezone(TZ)
            e["local"] = at.strftime("%d.%m.%Y %H:%M")
            entries.append(e)
        users_list = get_db().execute("SELECT id, username, full_name FROM users ORDER BY username").fetchall()
        return render_template("audit.html", entries=entries, f=f, users=users_list)

    # ------------------------------------------------------------ backups

    @app.route("/backup")
    @admin_required
    def backup():
        folder = backup_dir()
        files = []
        if os.path.isdir(folder):
            for name in sorted(os.listdir(folder), reverse=True):
                if name.startswith("hotel-") and name.endswith(".db"):
                    files.append({"name": name, "size": os.path.getsize(os.path.join(folder, name))})
        return render_template("backup.html", files=files, keep=BACKUP_KEEP_DAYS)

    @app.route("/backup/download.sql")
    @admin_required
    def backup_sql():
        audit("მონაცემების ჩამოტვირთვა (.sql)", "system")
        get_db().commit()
        stamp = datetime.now(TZ).strftime("%Y-%m-%d_%H-%M")
        return Response(sql_dump(), mimetype="application/sql",
                        headers={"Content-Disposition": f"attachment; filename=hotel-{stamp}.sql"})

    @app.route("/backup/file/<name>")
    @admin_required
    def backup_file(name):
        from flask import send_from_directory
        if not (name.startswith("hotel-") and name.endswith(".db")) or "/" in name or ".." in name:
            abort(404)
        audit("სარეზერვო ფაილის ჩამოტვირთვა", "system", None, name)
        get_db().commit()
        return send_from_directory(backup_dir(), name, as_attachment=True)


app = create_app() if os.environ.get("HOTEL_NO_AUTOAPP") != "1" else None

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
