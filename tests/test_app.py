import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["HOTEL_NO_AUTOAPP"] = "1"
from app import calc, create_app  # noqa: E402


@pytest.fixture
def app(tmp_path):
    return create_app({"DATABASE": str(tmp_path / "t.db"), "SECRET_KEY": "test", "TESTING": True})


def csrf(client, url="/login"):
    html = client.get(url).get_data(as_text=True)
    return re.search(r'name="_csrf" value="([^"]+)"', html).group(1)


# required booking fields (deposit amount and the plans-to-extend answer)
REQ = {"deposit": "0", "plans_extend": "0"}


def post(client, url, data, page=None):
    data = dict(data, _csrf=csrf(client, page or url))
    return client.post(url, data=data)


@pytest.fixture
def admin(app):
    c = app.test_client()
    r = post(c, "/setup", {"username": "admin", "full_name": "ადმინი", "password": "secret1", "password2": "secret1"})
    assert r.status_code == 302
    return c


def test_calc():
    b = {"check_in": "2026-12-10", "check_out": "2026-12-13", "price": 100, "meal_price": 20,
         "meals": 1, "people": 2, "deposit": 50, "total_paid": 0, "deposit_paid": 1, "remaining_paid": 0}
    r = calc(b)
    assert r["nights"] == 3 and r["room_total"] == 300 and r["meal_total"] == 120
    assert r["total"] == 420 and r["remaining"] == 370 and r["received"] == 50 and r["unpaid"] == 370


def test_setup_seeds_52_rooms_and_requires_login(app):
    c = app.test_client()
    assert c.get("/").headers["Location"].endswith("/setup")
    post(c, "/setup", {"username": "a", "password": "secret1", "password2": "secret1"})
    html = c.get("/rooms").get_data(as_text=True)
    assert "ნომერი 52" in html and "ნომერი 53" not in html
    c2 = app.test_client()
    assert "/login" in c2.get("/rooms").headers["Location"]


def test_booking_flow_and_group_report(admin):
    post(admin, "/rooms/1/edit", {"name": "ნომერი 1", "price": "100", "meal_price": "20", "active": "1"})
    r = post(admin, "/bookings/new", dict(REQ, **{
        "room_id": "1", "check_in": "2027-01-10", "check_out": "2027-01-12", "people": "2", "meals": "1",
        "has_car": "1", "car_plate": "AB-123-CD", "deposit": "40", "deposit_paid": "1",
        "group_name": "სუხიშვილები", "guest_first": ["გიორგი", "ნინო"], "guest_last": ["ბერიძე", ""],
        "guest_pid": ["01001012345", ""], "guest_phone": ["555123456", ""], "extra_rooms": ["2", "3"],
        "price": "100", "meal_price": "20"}))
    assert r.status_code == 302
    html = admin.get("/reports?group=სუხიშვილები").get_data(as_text=True)
    assert "ნომერი 1" in html and "ნომერი 2" in html and "ნომერი 3" in html
    assert "280 ₾" in html  # 2 nights * 100 + 2*2*20
    # overlap is rejected
    r = post(admin, "/bookings/new", dict(REQ, **{"room_id": "1", "check_in": "2027-01-11", "check_out": "2027-01-15",
                                      "people": "1"}))
    assert "დაკავებულია" in r.get_data(as_text=True)
    # search by personal id
    assert "გიორგი" in admin.get("/bookings?q=01001012345").get_data(as_text=True)
    # dashboard on that date shows occupied
    html = admin.get("/?date=2027-01-11").get_data(as_text=True)
    assert "სუხიშვილები" in html
    assert admin.get("/reports.xlsx?group=სუხიშვილები").data[:2] == b"PK"


def test_operator_cannot_manage_rooms_or_prices(app, admin):
    post(admin, "/rooms/1/edit", {"name": "ნომერი 1", "price": "100", "meal_price": "0", "active": "1"})
    post(admin, "/users/new", {"username": "op", "full_name": "ოპ", "role": "operator", "password": "secret1", "active": "1"})
    op = app.test_client()
    post(op, "/login", {"username": "op", "password": "secret1"})
    assert op.get("/rooms/new").status_code == 403
    assert op.get("/users").status_code == 403
    r = post(op, "/bookings/new", dict(REQ, **{"room_id": "1", "check_in": "2027-02-01", "check_out": "2027-02-03",
                                   "people": "1", "price": "1"}), page="/bookings/new")
    assert r.status_code == 302
    html = op.get(r.headers["Location"]).get_data(as_text=True)
    assert "200 ₾" in html  # operator's price override ignored


def test_csrf_required(admin):
    assert admin.post("/rooms/bulk-price", data={"price": "5"}).status_code == 400


def test_availability_states(admin):
    def book(room, ci, co, extend=False):
        data = dict(REQ, room_id=str(room), check_in=ci, check_out=co, people="1")
        if extend:
            data["plans_extend"] = "1"
        assert post(admin, "/bookings/new", data).status_code == 302
    book(1, "2027-03-01", "2027-03-05")               # leaves on 5th
    book(2, "2027-03-01", "2027-03-05", extend=True)  # leaves on 5th, may extend
    book(3, "2027-03-04", "2027-03-08")               # overlaps
    data = admin.get("/api/availability?check_in=2027-03-05&check_out=2027-03-07").get_json()
    states = {r["id"]: r["state"] for r in data["rooms"]}
    assert states[1] == "freeing" and states[2] == "freeing_extend"
    assert states[3] == "busy" and states[4] == "free"
    assert admin.get("/api/availability?check_in=2027-03-05&check_out=2027-03-05").status_code == 400


def test_period_reports(admin):
    post(admin, "/rooms/1/edit", {"name": "ნომერი 1", "price": "100", "meal_price": "20", "active": "1"})
    post(admin, "/bookings/new", dict(REQ, **{"room_id": "1", "check_in": "2027-04-01", "check_out": "2027-04-04",
                                  "people": "2", "meals": "1", "has_car": "1", "car_plate": "TT-001-TT",
                                  "plans_extend": "1", "group_name": "სუხიშვილები",
                                  "guest_first": ["ლაშა"], "guest_last": ["ხუციშვილი"], "guest_pid": [""],
                                  "guest_phone": ["577000111"]}))
    post(admin, "/bookings/new", dict(REQ, **{"room_id": "2", "check_in": "2027-04-02", "check_out": "2027-04-03", "people": "1"}))
    q = "?date_from=2027-04-01&date_to=2027-04-03"
    html = admin.get("/reports/occupancy" + q).get_data(as_text=True)
    assert "დაკავებული ღამეები" in html and "<b>4</b>" in html  # 3 nights room 1 + 1 night room 2
    html = admin.get("/reports/rooms" + q).get_data(as_text=True)
    assert "ნომერი 1" in html and "<b>50</b>" in html  # 50 rooms free whole period
    assert "ლაშა" in admin.get("/reports/departures?date_from=2027-04-04&date_to=2027-04-04").get_data(as_text=True)
    html = admin.get("/reports/cars" + q).get_data(as_text=True)
    assert "TT-001-TT" in html and "ხუციშვილი" in html and "577000111" in html
    assert "ლაშა" in admin.get("/reports/extend" + q).get_data(as_text=True)
    html = admin.get("/reports/meals" + q).get_data(as_text=True)
    assert "120 ₾" in html  # 3 nights * 2 people * 20
    for kind in ("occupancy", "rooms", "departures", "cars", "extend", "meals", "finance"):
        r = admin.get(f"/reports/{kind}.xlsx" + q)
        assert r.status_code == 200 and r.data[:2] == b"PK"
    assert admin.get("/reports/nope").status_code == 404
    assert admin.get("/reports/occupancy").status_code == 200


def test_calendar_audit_backup_discount_cancel(app, admin):
    post(admin, "/rooms/1/edit", {"name": "ნომერი 1", "price": "100", "meal_price": "0", "active": "1"})
    r = post(admin, "/bookings/new", dict(REQ, **{"room_id": "1", "check_in": "2027-05-02", "check_out": "2027-05-05",
                                      "people": "1", "discount": "50", "deposit": "80", "deposit_paid": "1",
                                      "guest_first": ["მარიამი"], "guest_last": [""], "guest_pid": [""],
                                      "guest_phone": [""]}))
    bid = r.headers["Location"].rsplit("/", 1)[1]
    assert "250 ₾" in admin.get(f"/bookings/{bid}").get_data(as_text=True)  # 300 - 50
    html = admin.get("/reports/calendar?month=2027-05").get_data(as_text=True)
    assert "მარ" in html and "02.05.2027" in html and "31.05.2027" in html
    assert admin.get("/reports/calendar.xlsx?month=2027-05").data[:2] == b"PK"
    assert admin.get("/reports/calendar.xlsx?month=2027-05&view=dates").data[:2] == b"PK"
    assert "მარ" in admin.get("/reports/calendar?month=2027-05&view=dates").get_data(as_text=True)
    # cancel: deposit stays as income
    post(admin, f"/bookings/{bid}/status", {"action": "cancel"}, page=f"/bookings/{bid}")
    html = admin.get("/reports/finance?date_from=2027-05-01&date_to=2027-05-31").get_data(as_text=True)
    assert "80 ₾" in html
    # audit log
    html = admin.get("/audit").get_data(as_text=True)
    assert "ჯავშნის შექმნა" in html and "ჯავშნის გაუქმება" in html and "ნომრის შეცვლა" in html
    # backups
    r = admin.get("/backup/download.sql")
    assert b"CREATE TABLE" in r.data and "მარიამი".encode() in r.data
    html = admin.get("/backup").get_data(as_text=True)
    assert "hotel-" in html  # daily backup created
    # operator cannot see audit / backup
    post(admin, "/users/new", {"username": "op2", "role": "operator", "password": "secret1", "active": "1"})
    op = app.test_client()
    post(op, "/login", {"username": "op2", "password": "secret1"})
    assert op.get("/audit").status_code == 403 and op.get("/backup/download.sql").status_code == 403


def test_deposit_and_plans_extend_are_required(admin):
    base = {"room_id": "1", "check_in": "2027-06-01", "check_out": "2027-06-03", "people": "1"}
    form = admin.get("/bookings/new").get_data(as_text=True)
    assert re.search(r'name="deposit"[^>]*required', form)
    assert re.search(r'type="radio" name="plans_extend" value="1" required', form)
    assert "checked" not in re.search(r'<fieldset class="yesno">.*?</fieldset>', form, re.S).group(0)
    # deposit missing
    r = post(admin, "/bookings/new", dict(base, plans_extend="0"))
    assert r.status_code == 200 and "გარანტიის თანხა" in r.get_data(as_text=True)
    # plans_extend not answered
    r = post(admin, "/bookings/new", dict(base, deposit="50"))
    assert r.status_code == 200 and "გაგრძელებას" in r.get_data(as_text=True)
    r = post(admin, "/bookings/new", dict(base, deposit="50", plans_extend="maybe"))
    assert r.status_code == 200
    # both answered; deposit 0 entered explicitly is allowed
    r = post(admin, "/bookings/new", dict(base, deposit="0", plans_extend="0"))
    assert r.status_code == 302
    bid = r.headers["Location"].rsplit("/", 1)[1]
    html = admin.get(f"/bookings/{bid}/edit").get_data(as_text=True)
    assert 'name="deposit" id="deposit" value="0"' in html
    assert 'name="plans_extend" value="0" checked' in html


def test_calendar_print_shows_all_rooms_on_a4_pages(admin):
    # 52 seeded rooms + 18 new ones = 70: every room must be in the printable version, not only the first page
    for i in range(53, 71):
        post(admin, "/rooms/new", {"name": f"ნომერი {i}", "price": "100", "meal_price": "0", "active": "1"})
    html = admin.get("/reports/calendar?month=2027-05").get_data(as_text=True)
    printable = html.split('<div class="calprint', 1)[1]
    assert printable.count('<th class="pname">ნომერი ') == 70 and "ნომერი 70</th>" in printable
    assert printable.count('<tr class="phead">') == 1 and printable.count('<tr class="pfoot">') == 1  # repeated by thead/tfoot
    # dates horizontally: rooms are split into A4 pages of 30, each with the same header and footer
    html = admin.get("/reports/calendar?month=2027-05&view=dates").get_data(as_text=True)
    printable = html.split('<div class="calprint', 1)[1]
    assert printable.count('<table class="pcal">') == 3
    assert printable.count('<tr class="phead">') == 3 and printable.count('<tr class="pfoot">') == 3
    assert "ნომრები 1–30 (სულ 70)" in printable and "ნომრები 61–70 (სულ 70)" in printable
    assert printable.count('<th class="proom">') == 70
