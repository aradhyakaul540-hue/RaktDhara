"""
Historical camp analysis module (used by Insights; slot-creation UI added in Feature 2).
"""

import calendar
from db import get_db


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
