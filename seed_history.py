"""
Idempotent loader for synthetic forecasting & camp history CSVs in demo_data/.
Works on both SQLite and MySQL through db.py.
"""

import csv
import os

from camps import _ensure_camp_table
from db import get_db
from forecasting import _ensure_tables

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_data")


def seed_history(data_dir: str | None = None) -> dict:
    src = data_dir or DATA_DIR
    db = get_db()
    _ensure_tables(db)
    _ensure_camp_table(db)

    counts = {"demand_weekly": 0, "stock": 0, "camps": 0}
    cur = db.cursor()
    try:
        # 1. demand_weekly.csv
        with open(os.path.join(src, "demand_weekly.csv"), "r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                cur.execute(
                    "SELECT id FROM demand_history WHERE week_start=%s AND blood_group=%s AND component=%s",
                    (row["week_start"], row["blood_group"], row["component"]),
                )
                existing = cur.fetchone()
                if existing:
                    cur.execute(
                        "UPDATE demand_history SET units_requested=%s, units_issued=%s, is_synthetic=1 WHERE id=%s",
                        (int(row["units_requested"]), int(row["units_issued"]), existing[0]),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO demand_history (week_start, blood_group, component, units_requested, units_issued, is_synthetic)
                        VALUES (%s,%s,%s,%s,%s,1)
                        """,
                        (row["week_start"], row["blood_group"], row["component"], int(row["units_requested"]), int(row["units_issued"])),
                    )
                counts["demand_weekly"] += 1

        # 2. stock.csv
        with open(os.path.join(src, "stock.csv"), "r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                cur.execute(
                    "SELECT id FROM blood_stock WHERE blood_group=%s AND component=%s",
                    (row["blood_group"], row["component"]),
                )
                existing = cur.fetchone()
                if existing:
                    cur.execute(
                        "UPDATE blood_stock SET units_available=%s, is_synthetic=1, updated_at=NOW() WHERE id=%s",
                        (int(row["units_available"]), existing[0]),
                    )
                else:
                    cur.execute(
                        "INSERT INTO blood_stock (blood_group, component, units_available, is_synthetic) VALUES (%s,%s,%s,1)",
                        (row["blood_group"], row["component"], int(row["units_available"])),
                    )
                counts["stock"] += 1

        # 3. camps.csv
        with open(os.path.join(src, "camps.csv"), "r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                cur.execute(
                    "SELECT id FROM camp_history WHERE place=%s AND camp_month=%s AND camp_year=%s",
                    (row["place"], int(row["camp_month"]), int(row["camp_year"])),
                )
                existing = cur.fetchone()
                if existing:
                    cur.execute(
                        "UPDATE camp_history SET units_collected=%s, is_synthetic=1 WHERE id=%s",
                        (int(row["units_collected"]), existing[0]),
                    )
                else:
                    cur.execute(
                        "INSERT INTO camp_history (place, camp_month, camp_year, units_collected, is_synthetic) VALUES (%s,%s,%s,%s,1)",
                        (row["place"], int(row["camp_month"]), int(row["camp_year"]), int(row["units_collected"])),
                    )
                counts["camps"] += 1

        db.commit()
    finally:
        cur.close()
        db.close()

    return counts


if __name__ == "__main__":
    res = seed_history()
    print(
        f"✅ Seeded synthetic history: {res['demand_weekly']} weekly demand rows, "
        f"{res['stock']} stock rows, {res['camps']} camp rows."
    )
