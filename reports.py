"""პერიოდის რეპორტები.

თითოეული ფუნქცია იღებს პერიოდს (date_from .. date_to, ორივე ჩათვლით — ღამეები)
და აბრუნებს ერთ სტრუქტურას, რომელსაც ერთი შაბლონი და ერთი CSV ექსპორტი ხატავს:

    {"summary": [(label, value)], "tables": [{"title", "columns", "rows", "footer"}]}

columns = [(label, kind)], kind: "" | "num" | "money" | "date"
rows    = [{"cells": [...], "booking_id": id|None, "cls": ""}]
"""
from datetime import timedelta

from db import get_db

# (slug, title) — ჩანართების თანმიმდევრობა
KINDS = [
    ("occupancy", "დატვირთვა დღეებით"),
    ("rooms", "დაჯავშნილი / თავისუფალი ნომრები"),
    ("departures", "გასვლები"),
    ("cars", "მანქანები"),
    ("extend", "გაგრძელება"),
    ("meals", "კვება"),
]


def _days(d_from, d_to):
    d = d_from
    while d <= d_to:
        yield d
        d += timedelta(days=1)


def _overlapping(d_from, d_to, extra_where="", params=()):
    """Active bookings that have at least one night inside the period."""
    from app import enrich  # local import: app imports this module
    end = (d_to + timedelta(days=1)).isoformat()
    return enrich(get_db().execute(
        f"""SELECT b.*, r.name AS room_name, r.sort_order FROM bookings b JOIN rooms r ON r.id = b.room_id
            WHERE b.status = 'active' AND b.check_in < ? AND b.check_out > ? {extra_where}
            ORDER BY r.sort_order, b.check_in""",
        (end, d_from.isoformat(), *params)).fetchall())


def _guest_name(b):
    names = [f"{x['first_name']} {x['last_name']}".strip() for x in b["guests"]]
    names = [n for n in names if n]
    return ", ".join(names) or b["group_name"] or ""


def _phone(b):
    return next((x["phone"] for x in b["guests"] if x["phone"]), "")


def _nights_in(b, d_from, d_to):
    return sum(1 for d in _days(d_from, d_to) if b["check_in"] <= d.isoformat() < b["check_out"])


def _active_rooms():
    return get_db().execute("SELECT * FROM rooms WHERE active = 1 ORDER BY sort_order, id").fetchall()


# ---------------------------------------------------------------- 1. დატვირთვა

def occupancy(d_from, d_to):
    rooms = _active_rooms()
    total = len(rooms)
    end = (d_to + timedelta(days=1)).isoformat()
    from app import enrich
    bookings = enrich(get_db().execute(
        """SELECT b.*, r.name AS room_name FROM bookings b JOIN rooms r ON r.id = b.room_id
           WHERE b.status = 'active' AND b.check_in <= ? AND b.check_out >= ?""",
        (end, d_from.isoformat())).fetchall())
    rows, occ_sum, people_sum = [], 0, 0
    for d in _days(d_from, d_to):
        iso = d.isoformat()
        staying = [b for b in bookings if b["check_in"] <= iso < b["check_out"]]
        occ = len(staying)
        people = sum(b["people"] for b in staying)
        occ_sum += occ
        people_sum += people
        rows.append({"cells": [
            iso, occ, total - occ, f"{round(100 * occ / total) if total else 0}%",
            sum(1 for b in bookings if b["check_in"] == iso),
            sum(1 for b in bookings if b["check_out"] == iso),
            people, sum(b["people"] for b in staying if b["meals"]),
        ]})
    days = len(rows) or 1
    return {
        "summary": [
            ("ნომრები", total),
            ("დღეები", len(rows)),
            ("დაკავებული ღამეები", occ_sum),
            ("თავისუფალი ღამეები", total * len(rows) - occ_sum),
            ("საშუალო დატვირთვა", f"{round(100 * occ_sum / (total * days)) if total else 0}%"),
            ("სტუმარ-ღამეები", people_sum),
        ],
        "tables": [{
            "title": "დღეების მიხედვით",
            "columns": [("თარიღი", "date"), ("დაკავებული", "num"), ("თავისუფალი", "num"),
                        ("დატვირთვა", "num"), ("ჩამოდის", "num"), ("გადის", "num"),
                        ("სტუმრები", "num"), ("კვება (ადამ.)", "num")],
            "rows": rows,
        }],
    }


# ---------------------------------------------------------------- 2. დაჯავშნილი / თავისუფალი

def rooms_status(d_from, d_to):
    days = (d_to - d_from).days + 1
    bookings = _overlapping(d_from, d_to)
    by_room = {}
    for b in bookings:
        by_room.setdefault(b["room_id"], []).append(b)
    busy_rows, partial_rows, free_rows = [], [], []
    for room in _active_rooms():
        bs = by_room.get(room["id"], [])
        if not bs:
            free_rows.append({"cells": [room["name"]]})
            continue
        nights = sum(_nights_in(b, d_from, d_to) for b in bs)
        detail = "; ".join(
            f"{_guest_name(b) or '—'} ({b['check_in'][8:10]}.{b['check_in'][5:7]}–{b['check_out'][8:10]}.{b['check_out'][5:7]})"
            for b in bs)
        row = {"cells": [room["name"], nights, days - nights, detail], "booking_id": bs[0]["id"]}
        (busy_rows if nights >= days else partial_rows).append(row)
    cols = [("ნომერი", ""), ("დაკავებული ღამე", "num"), ("თავისუფალი ღამე", "num"), ("სტუმრები და თარიღები", "")]
    return {
        "summary": [
            ("მთელი პერიოდი დაკავებული", len(busy_rows)),
            ("ნაწილობრივ დაკავებული", len(partial_rows)),
            ("მთელი პერიოდი თავისუფალი", len(free_rows)),
        ],
        "tables": [
            {"title": "მთელი პერიოდი დაკავებული", "columns": cols, "rows": busy_rows},
            {"title": "ნაწილობრივ დაკავებული", "columns": cols, "rows": partial_rows},
            {"title": "მთელი პერიოდი თავისუფალი", "columns": [("ნომერი", "")], "rows": free_rows},
        ],
    }


# ---------------------------------------------------------------- 3. გასვლები

def departures(d_from, d_to):
    from app import enrich
    rows_db = enrich(get_db().execute(
        """SELECT b.*, r.name AS room_name FROM bookings b JOIN rooms r ON r.id = b.room_id
           WHERE b.status = 'active' AND b.check_out >= ? AND b.check_out <= ?
           ORDER BY b.check_out, r.sort_order""", (d_from.isoformat(), d_to.isoformat())).fetchall())
    rows = [{
        "cells": [b["check_out"], b["room_name"], _guest_name(b), _phone(b), b["group_name"],
                  "კი" if b["plans_extend"] else "", b["unpaid"]],
        "booking_id": b["id"], "cls": "warnrow" if b["plans_extend"] else "",
    } for b in rows_db]
    return {
        "summary": [("გასვლები", len(rows)),
                    ("მათგან აგრძელებს", sum(1 for b in rows_db if b["plans_extend"])),
                    ("გადასახდელი", sum(b["unpaid"] for b in rows_db))],
        "tables": [{
            "title": "ნომრები, რომლებიც პერიოდში თავისუფლდება",
            "columns": [("გასვლის თარიღი", "date"), ("ნომერი", ""), ("სტუმარი", ""), ("ტელეფონი", ""),
                        ("ჯგუფი", ""), ("აგრძელებს", ""), ("გადასახდელი", "money")],
            "rows": rows,
        }],
        "money_summary": {"გადასახდელი"},
    }


# ---------------------------------------------------------------- 4. მანქანები

def cars(d_from, d_to):
    bookings = _overlapping(d_from, d_to, "AND b.has_car = 1")
    rows = []
    for b in bookings:
        g = next((x for x in b["guests"] if x["first_name"] or x["last_name"]), None)
        rows.append({"cells": [
            b["car_plate"], g["first_name"] if g else "", g["last_name"] if g else "", _phone(b),
            b["room_name"], b["check_in"], b["check_out"],
        ], "booking_id": b["id"]})
    return {
        "summary": [("მანქანები", len(rows))],
        "tables": [{
            "title": "სტუმრები მანქანით",
            "columns": [("მანქანის ნომერი", ""), ("სახელი", ""), ("გვარი", ""), ("ტელეფონი", ""),
                        ("ოთახი", ""), ("ჩამოსვლა", "date"), ("წასვლა", "date")],
            "rows": rows,
        }],
    }


# ---------------------------------------------------------------- 5. გაგრძელება

def extend(d_from, d_to):
    bookings = sorted(_overlapping(d_from, d_to, "AND b.plans_extend = 1"), key=lambda b: b["check_out"])
    rows = [{"cells": [b["room_name"], _guest_name(b), _phone(b), b["group_name"], b["check_in"], b["check_out"]],
             "booking_id": b["id"]} for b in bookings]
    return {
        "summary": [("აპირებს გაგრძელებას", len(rows))],
        "tables": [{
            "title": "ჯავშნები მონიშვნით „გაგრძელებას აპირებს“",
            "columns": [("ნომერი", ""), ("სტუმარი", ""), ("ტელეფონი", ""), ("ჯგუფი", ""),
                        ("ჩამოსვლა", "date"), ("წასვლა", "date")],
            "rows": rows,
        }],
    }


# ---------------------------------------------------------------- 6. კვება

def meals(d_from, d_to):
    bookings = _overlapping(d_from, d_to, "AND b.meals = 1")
    daily = []
    for d in _days(d_from, d_to):
        iso = d.isoformat()
        staying = [b for b in bookings if b["check_in"] <= iso < b["check_out"]]
        daily.append({"cells": [iso, len(staying), sum(b["people"] for b in staying)]})
    rows, portions, amount = [], 0, 0.0
    for b in bookings:
        n = _nights_in(b, d_from, d_to)
        total = round(n * b["people"] * b["meal_price"], 2)
        portions += n * b["people"]
        amount += total
        rows.append({"cells": [b["room_name"], _guest_name(b), b["group_name"], b["people"], n,
                               b["meal_price"], total], "booking_id": b["id"]})
    return {
        "summary": [("ნომრები კვებით", len(rows)), ("ულუფა (ადამიანი × ღამე)", portions),
                    ("კვების თანხა", round(amount, 2))],
        "money_summary": {"კვების თანხა"},
        "tables": [
            {"title": "დღეების მიხედვით", "rows": daily,
             "columns": [("თარიღი", "date"), ("ნომრები", "num"), ("ადამიანები", "num")]},
            {"title": "ნომრების მიხედვით", "rows": rows,
             "columns": [("ნომერი", ""), ("სტუმარი", ""), ("ჯგუფი", ""), ("ადამიანი", "num"),
                         ("ღამე პერიოდში", "num"), ("ფასი 1 ადამ.", "money"), ("ჯამი პერიოდში", "money")]},
        ],
    }


BUILDERS = {
    "occupancy": occupancy,
    "rooms": rooms_status,
    "departures": departures,
    "cars": cars,
    "extend": extend,
    "meals": meals,
}
