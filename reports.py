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
    ("calendar", "თვის ცხრილი"),
    ("rooms", "დაჯავშნილი / თავისუფალი ნომრები"),
    ("departures", "გასვლები"),
    ("cars", "მანქანები"),
    ("extend", "გაგრძელება"),
    ("meals", "კვება"),
    ("finance", "ფინანსები"),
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


# ---------------------------------------------------------------- 7. ფინანსები

def finance(d_from, d_to):
    """ჯავშნები, რომელთა ჩამოსვლის თარიღი პერიოდშია (გაუქმებულებიც: გადახდილი გარანტია შემოსავალია)."""
    from app import enrich
    bookings = enrich(get_db().execute(
        """SELECT b.*, r.name AS room_name FROM bookings b JOIN rooms r ON r.id = b.room_id
           WHERE b.check_in >= ? AND b.check_in <= ? ORDER BY b.check_in, r.sort_order""",
        (d_from.isoformat(), d_to.isoformat())).fetchall())
    active = [b for b in bookings if b["status"] == "active"]
    cancelled = [b for b in bookings if b["status"] == "cancelled"]
    debtors = sorted((b for b in active if b["unpaid"] > 0), key=lambda b: -b["unpaid"])
    all_rows = [{
        "cells": [b["room_name"], _guest_name(b), b["check_in"], b["check_out"], b["nights"],
                  b["room_total"], b["meal_total"], b["discount"] if b["status"] == "active" else 0,
                  b["total"], b["deposit"], b["received"], b["unpaid"],
                  "გაუქმებული" if b["status"] == "cancelled" else ""],
        "booking_id": b["id"], "cls": "cancelled" if b["status"] == "cancelled" else "",
    } for b in bookings]
    debt_rows = [{
        "cells": [_guest_name(b), _phone(b), b["room_name"], b["group_name"], b["check_in"], b["check_out"],
                  b["total"], b["received"], b["unpaid"]],
        "booking_id": b["id"],
    } for b in debtors]
    money = lambda xs, k: round(sum(b[k] for b in xs), 2)  # noqa: E731
    return {
        "summary": [
            ("ჯავშნები", len(active)),
            ("ჯამი (გადასახდელი სულ)", money(active, "total")),
            ("მიღებული", money(bookings, "received")),
            ("გადაუხდელი", money(active, "unpaid")),
            ("ფასდაკლებები", round(sum(b["discount"] or 0 for b in active), 2)),
            ("გაუქმებულის გარანტია", money(cancelled, "kept_deposit")),
        ],
        "money_summary": {"ჯამი (გადასახდელი სულ)", "მიღებული", "გადაუხდელი", "ფასდაკლებები",
                          "გაუქმებულის გარანტია"},
        "tables": [
            {"title": "ვის ემართება", "rows": debt_rows,
             "columns": [("სტუმარი", ""), ("ტელეფონი", ""), ("ნომერი", ""), ("ჯგუფი", ""),
                         ("ჩამოსვლა", "date"), ("წასვლა", "date"), ("ჯამი", "money"),
                         ("მიღებული", "money"), ("ემართება", "money")]},
            {"title": "ყველა ჯავშანი პერიოდში (ჩამოსვლის თარიღით)", "rows": all_rows,
             "columns": [("ნომერი", ""), ("სტუმარი", ""), ("ჩამოსვლა", "date"), ("წასვლა", "date"),
                         ("ღამე", "num"), ("ნომრები", "money"), ("კვება", "money"), ("ფასდაკლება", "money"),
                         ("ჯამი", "money"), ("გარანტია", "money"), ("მიღებული", "money"),
                         ("გადაუხდელი", "money"), ("სტატუსი", "")]},
        ],
    }


# ---------------------------------------------------------------- Excel

def to_xlsx(title, period, data):
    """Report structure -> .xlsx bytes."""
    import io
    from datetime import date as _date

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "რეპორტი"[:31]
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="E8ECF2")
    money_fmt = '#,##0.00 "₾"'
    ws.append([title]); ws["A1"].font = Font(bold=True, size=14)
    ws.append([period])
    ws.append([])
    money_keys = data.get("money_summary") or set()
    for label, value in data["summary"]:
        ws.append([label, value])
        ws.cell(ws.max_row, 1).font = bold
        if label in money_keys:
            ws.cell(ws.max_row, 2).number_format = money_fmt
    widths = {}
    for t in data["tables"]:
        ws.append([])
        ws.append([t["title"]]); ws.cell(ws.max_row, 1).font = Font(bold=True, size=12)
        ws.append([c[0] for c in t["columns"]])
        for i in range(1, len(t["columns"]) + 1):
            cell = ws.cell(ws.max_row, i)
            cell.font = bold
            cell.fill = head_fill
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        for r in t["rows"]:
            values = []
            for v, (_label, kind) in zip(r["cells"], t["columns"]):
                if kind == "date" and isinstance(v, str) and len(v) == 10:
                    v = _date.fromisoformat(v)
                values.append(v)
            ws.append(values)
            for i, (_label, kind) in enumerate(t["columns"], start=1):
                cell = ws.cell(ws.max_row, i)
                if kind == "money":
                    cell.number_format = money_fmt
                elif kind == "date":
                    cell.number_format = "DD.MM.YYYY"
                widths[i] = max(widths.get(i, 10), min(len(str(cell.value or "")) + 2, 45))
        for i, (label, _k) in enumerate(t["columns"], start=1):
            widths[i] = max(widths.get(i, 10), min(len(label) + 2, 30))
    for i, w in widths.items():
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.column_dimensions["A"].width = max(ws.column_dimensions["A"].width or 0, 28)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- თვის ცხრილი (თარიღები × ნომრები)

# ბეჭდვისას (A4, თარიღები ვერტიკალურად) ერთ გვერდზე ამდენი ნომრის სვეტი ეტევა; დანარჩენი გადადის შემდეგ გვერდზე
PRINT_ROOMS_PER_PAGE = 30


def calendar(d_from, d_to):
    """Matrix: one row per date, one column per room; each cell = that night's status."""
    rooms = _active_rooms()
    end = (d_to + timedelta(days=1)).isoformat()
    from app import enrich
    bookings = enrich(get_db().execute(
        """SELECT b.*, r.name AS room_name FROM bookings b JOIN rooms r ON r.id = b.room_id
           WHERE b.status = 'active' AND b.check_in <= ? AND b.check_out >= ?""",
        (end, d_from.isoformat())).fetchall())
    by_room = {}
    for b in bookings:
        by_room.setdefault(b["room_id"], []).append(b)
    rows = []
    for d in _days(d_from, d_to):
        iso = d.isoformat()
        cells, occupied = [], 0
        for room in rooms:
            bs = by_room.get(room["id"], [])
            stay = next((b for b in bs if b["check_in"] <= iso < b["check_out"]), None)
            leaving = next((b for b in bs if b["check_out"] == iso), None)
            if stay:
                occupied += 1
                state = "arrive" if stay["check_in"] == iso else "stay"
                who = _guest_name(stay) or "სტუმარი"
                cells.append({"state": state, "booking_id": stay["id"], "extend": bool(stay["plans_extend"]),
                              "out": bool(leaving), "label": who[:3],
                              "title": f"{room['name']}: {who}, {stay['check_in'][8:10]}.{stay['check_in'][5:7]}"
                                       f"–{stay['check_out'][8:10]}.{stay['check_out'][5:7]}"
                                       + (f", ჯგუფი: {stay['group_name']}" if stay["group_name"] else "")
                                       + (", აპირებს გაგრძელებას" if stay["plans_extend"] else "")})
            else:
                cells.append({"state": "free", "out": bool(leaving), "extend": bool(leaving and leaving["plans_extend"]),
                              "label": "", "booking_id": None,
                              "title": f"{room['name']}: თავისუფალი" + (", დღეს გადის წინა სტუმარი" if leaving else "")})
        rows.append({"date": iso, "weekday": d.weekday(), "cells": cells,
                     "occupied": occupied, "free": len(rooms) - occupied})
    return {"rooms": rooms, "rows": rows}


def _cell_text(c):
    text = c["label"]
    if c["state"] == "arrive":
        text = "▶" + text
    if c["extend"] and c["state"] != "free":
        text += "*"
    if c["out"] and c["state"] == "free":
        text = "◀"
    return text


def calendar_xlsx(title, period, data, by_rooms=True):
    """by_rooms=True: rows = rooms, columns = dates; otherwise rows = dates, columns = rooms."""
    import io
    from datetime import date as _date

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    fills = {"free": "E9F7EE", "stay": "FADADA", "arrive": "FFF0B3"}
    wb = Workbook()
    ws = wb.active
    ws.title = "თვის ცხრილი"
    ws.append([title, period])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["ნიშნები: სახელი = დაკავებული; ▶ = ჩამოდის; * = აპირებს გაგრძელებას; ◀ = წინა სტუმარი გადის"])
    rooms, rows = data["rooms"], data["rows"]

    def paint(r, col, c):
        cell = ws.cell(r, col)
        cell.fill = PatternFill("solid", fgColor=fills[c["state"]])
        cell.alignment = Alignment(horizontal="center")

    if by_rooms:
        ws.append(["ნომერი"] + [_date.fromisoformat(x["date"]) for x in rows])
        for i in range(2, len(rows) + 2):
            ws.cell(3, i).number_format = "DD.MM"
            ws.cell(3, i).alignment = Alignment(text_rotation=90, horizontal="center")
            ws.cell(3, i).font = Font(bold=True)
        for ri, room in enumerate(rooms):
            ws.append([room["name"]] + [_cell_text(x["cells"][ri]) for x in rows])
            for j, x in enumerate(rows, start=2):
                paint(ws.max_row, j, x["cells"][ri])
        ws.append(["დაკავებული"] + [x["occupied"] for x in rows])
        ws.append(["თავისუფალი"] + [x["free"] for x in rows])
        ws.column_dimensions["A"].width = 14
        for i in range(2, len(rows) + 2):
            ws.column_dimensions[get_column_letter(i)].width = 5
    else:
        ws.append(["თარიღი"] + [r["name"] for r in rooms] + ["დაკავებული", "თავისუფალი"])
        for c in ws[3]:
            c.font = Font(bold=True)
            c.alignment = Alignment(text_rotation=90, horizontal="center")
        ws["A3"].alignment = Alignment()
        for x in rows:
            ws.append([_date.fromisoformat(x["date"])] + [_cell_text(c) for c in x["cells"]] + [x["occupied"], x["free"]])
            ws.cell(ws.max_row, 1).number_format = "DD.MM.YYYY"
            for i, c in enumerate(x["cells"], start=2):
                paint(ws.max_row, i, c)
        ws.column_dimensions["A"].width = 12
        for i in range(2, len(rooms) + 2):
            ws.column_dimensions[get_column_letter(i)].width = 5
    ws.freeze_panes = "B4"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

BUILDERS = {
    "occupancy": occupancy,
    "calendar": calendar,
    "rooms": rooms_status,
    "departures": departures,
    "cars": cars,
    "extend": extend,
    "meals": meals,
    "finance": finance,
}
