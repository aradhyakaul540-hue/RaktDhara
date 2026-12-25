"""
Historical camp analysis module (used by Insights; slot-creation UI added in Feature 2).
"""

import calendar
from datetime import datetime
import re
import uuid

import appointments as appt_mod
from db import get_db


def make_camp_code(place: str, start_dt: str) -> str:
    slug = re.sub(r"[^A-Z0-9]+", "", (place or "CAMP").upper())[:6] or "CAMP"
    date_part = re.sub(r"[^0-9]", "", (start_dt or "")[:10])
    if len(date_part) == 8:
        date_part = date_part[2:]  # YYMMDD
    return f"{slug}{date_part}{uuid.uuid4().hex[:3].upper()}"


def list_created_camp_slots() -> dict[str, list[dict]]:
    """Map lowercased place -> list of active camp slots created so far."""
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        cur.execute(
            """
            SELECT id, place, start_time, capacity, camp_code
            FROM slots
            WHERE is_active = 1 AND camp_code IS NOT NULL
            ORDER BY start_time ASC
            """
        )
        mapping: dict[str, list[dict]] = {}
        for r in cur.fetchall():
            mapping.setdefault((r["place"] or "").strip().lower(), []).append(r)
        return mapping
    finally:
        cur.close()
        db.close()


def create_camp_slot_from_suggestion(place: str, start_time: str, capacity: int) -> dict:
    """
    Create a bookable camp slot using the existing `appointments.create_slot()`.
    Blocks creating the same place and calendar date twice.
    """
    clean_place = (place or "").strip()
    clean_start = (start_time or "").strip().replace("T", " ")
    if not clean_place or not clean_start:
        return {"ok": False, "error": "place_and_time_required"}
    if len(clean_start) == 16:
        clean_start += ":00"
    try:
        dt = datetime.strptime(clean_start[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return {"ok": False, "error": "invalid_datetime"}

    cap = int(capacity or 0)
    if cap < 1:
        return {"ok": False, "error": "invalid_capacity"}

    date_prefix = dt.strftime("%Y-%m-%d")

    # Duplicate guard: same place + same calendar date
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        cur.execute("SELECT id, place, start_time, camp_code FROM slots WHERE is_active = 1")
        for row in cur.fetchall():
            existing_place = (row.get("place") or "").strip().lower()
            existing_date = str(row.get("start_time") or "")[:10]
            if existing_place == clean_place.lower() and existing_date == date_prefix:
                return {
                    "ok": False,
                    "error": "duplicate_place_date",
                    "existing_camp_code": row.get("camp_code"),
                }
    finally:
        cur.close()
        db.close()

    camp_code = make_camp_code(clean_place, clean_start)
    slot_id = appt_mod.create_slot(
        place=clean_place,
        start_time=dt.strftime("%Y-%m-%d %H:%M:%S"),
        capacity=cap,
        camp_code=camp_code,
    )
    return {
        "ok": True,
        "slot_id": slot_id,
        "camp_code": camp_code,
        "place": clean_place,
        "start_time": dt.strftime("%Y-%m-%d %H:%M:%S"),
        "capacity": cap,
    }


def _ensure_camp_table(db):
    cur = db.cursor()
    try:
        if getattr(db, "backend", "sqlite") == "mysql":
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS camp_history (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    place VARCHAR(255) NOT NULL,
                    camp_month INT NOT NULL,
                    camp_year INT NOT NULL,
                    units_collected INT NOT NULL DEFAULT 0,
                    is_synthetic BOOLEAN DEFAULT TRUE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE KEY unique_camp_place_month_year (place, camp_month, camp_year)
                )
                """
            )
        else:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS camp_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    place TEXT NOT NULL,
                    camp_month INTEGER NOT NULL,
                    camp_year INTEGER NOT NULL,
                    units_collected INTEGER NOT NULL DEFAULT 0,
                    is_synthetic INTEGER DEFAULT 1,
                    created_at TEXT DEFAULT (datetime('now', 'localtime')),
                    UNIQUE(place, camp_month, camp_year)
                )
                """
            )
        db.commit()
    finally:
        cur.close()


def suggest_camps(top_n: int = 6) -> list[dict]:
    """Return past camp locations ranked by historical average units collected."""
    db = get_db()
    _ensure_camp_table(db)
    cur = db.cursor(dictionary=True)
    try:
        cur.execute(
            """
            SELECT place, camp_month,
                   COUNT(*) AS past_camps,
                   AVG(units_collected) AS avg_units,
                   MAX(units_collected) AS max_units
            FROM camp_history
            GROUP BY place, camp_month
            ORDER BY avg_units DESC, past_camps DESC
            LIMIT %s
            """,
            (int(top_n),),
        )
        rows = cur.fetchall()
        for r in rows:
            m = int(r["camp_month"])
            r["month_name"] = calendar.month_name[m] if 1 <= m <= 12 else str(m)
            r["avg_units"] = round(float(r["avg_units"] or 0), 1)
            r["past_camps"] = int(r["past_camps"] or 0)
        return rows
    finally:
        cur.close()
        db.close()
