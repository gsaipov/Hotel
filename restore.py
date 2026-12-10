"""მონაცემების აღდგენა სარეზერვო ფაილიდან.

    python restore.py hotel-2026-12-10_18-30.sql     # .sql ფაილიდან (ჩამოტვირთული აპლიკაციიდან)
    python restore.py data/backups/hotel-2026-12-10.db  # ყოველდღიური .db ასლიდან

არსებული ბაზა არ იშლება: გადაინახება სახელით hotel.db.before-restore-<დრო>.
ბაზის მისამართი: HOTEL_DATA_DIR ცვლადი (ნაგულისხმევად ./data).
აღდგენის შემდეგ აპლიკაცია თავიდან გაუშვით.
"""
import os
import shutil
import sqlite3
import sys
from datetime import datetime


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    source = sys.argv[1]
    if not os.path.isfile(source):
        sys.exit(f"ფაილი ვერ მოიძებნა: {source}")
    data_dir = os.environ.get("HOTEL_DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
    os.makedirs(data_dir, exist_ok=True)
    target = os.path.join(data_dir, "hotel.db")

    tmp = target + ".restoring"
    if os.path.exists(tmp):
        os.remove(tmp)
    if source.endswith(".sql"):
        with open(source, encoding="utf-8") as f:
            script = f.read()
        conn = sqlite3.connect(tmp)
        conn.executescript(script)
        conn.close()
    else:
        shutil.copyfile(source, tmp)
    conn = sqlite3.connect(tmp)
    rooms = conn.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
    bookings = conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
    conn.close()

    if os.path.exists(target):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.move(target, f"{target}.before-restore-{stamp}")
    shutil.move(tmp, target)
    print(f"აღდგა: {rooms} ნომერი, {bookings} ჯავშანი -> {target}")


if __name__ == "__main__":
    main()
