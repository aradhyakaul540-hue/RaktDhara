"""
Feature 1: Transparent Demand Forecasting (Demo — Synthetic Data).

Uses a simple weighted moving average over historical weekly `demand_history`
rows and compares expected demand against current `blood_stock`.
Never auto-rejects requests or makes clinical decisions.
"""

import config
from db import get_db


def _ensure_tables(db):
    """Create forecasting tables if running against an older pre-insights DB."""
    cur = db.cursor()
    try:
        if getattr(db, "backend", "sqlite") == "mysql":
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS demand_history (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    week_start DATE NOT NULL,
                    blood_group VARCHAR(5) NOT NULL,
                    component VARCHAR(20) NOT NULL,
                    units_requested INT NOT NULL DEFAULT 0,
                    units_issued INT NOT NULL DEFAULT 0,
                    is_synthetic BOOLEAN DEFAULT TRUE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE KEY unique_week_group_comp (week_start, blood_group, component)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS blood_stock (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    blood_group VARCHAR(5) NOT NULL,
                    component VARCHAR(20) NOT NULL,
                    units_available INT NOT NULL DEFAULT 0,
                    is_synthetic BOOLEAN DEFAULT TRUE,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    UNIQUE KEY unique_stock_group_comp (blood_group, component)
                )
                """
            )
        else:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS demand_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    week_start TEXT NOT NULL,
                    blood_group TEXT NOT NULL,
                    component TEXT NOT NULL,
                    units_requested INTEGER NOT NULL DEFAULT 0,
                    units_issued INTEGER NOT NULL DEFAULT 0,
                    is_synthetic INTEGER DEFAULT 1,
                    created_at TEXT DEFAULT (datetime('now', 'localtime')),
                    UNIQUE(week_start, blood_group, component)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS blood_stock (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    blood_group TEXT NOT NULL,
                    component TEXT NOT NULL,
                    units_available INTEGER NOT NULL DEFAULT 0,
                    is_synthetic INTEGER DEFAULT 1,
                    updated_at TEXT DEFAULT (datetime('now', 'localtime')),
                    UNIQUE(blood_group, component)
                )
                """
            )
        db.commit()
    finally:
        cur.close()


def weighted_moving_average(values: list[float]) -> float:
    """Linearly increasing weights (recent weeks weigh more)."""
    if not values:
        return 0.0
    weights = [i + 1 for i in range(len(values))]
    return sum(v * w for v, w in zip(values, weights)) / sum(weights)


def forecast_demand_vs_supply(component: str = "WHOLE_BLOOD", window_weeks: int = 8) -> dict:
    """
    Return forecast vs. current stock for all 8 blood groups for a component.
    Status:
      - SHORTAGE: current_stock < expected_demand
      - LOW:      current_stock < expected_demand * 1.2
      - OK:       otherwise
    """
    comp = (component or "WHOLE_BLOOD").strip().upper()
    if comp not in config.VALID_COMPONENTS:
        comp = "WHOLE_BLOOD"

    db = get_db()
    _ensure_tables(db)
    cur = db.cursor(dictionary=True)
    rows = []
    has_synthetic = False
    try:
        for bg in config.VALID_BLOOD_GROUPS:
            cur.execute(
                """
                SELECT week_start, units_requested, is_synthetic
                FROM demand_history
                WHERE blood_group = %s AND component = %s
                ORDER BY week_start DESC
                LIMIT %s
                """,
                (bg, comp, int(window_weeks)),
            )
            hist = list(reversed(cur.fetchall()))
            if any(h.get("is_synthetic") for h in hist):
                has_synthetic = True
            series = [float(h["units_requested"]) for h in hist]
            expected = round(weighted_moving_average(series), 1)

            cur.execute(
                """
                SELECT units_available, is_synthetic
                FROM blood_stock
                WHERE blood_group = %s AND component = %s
                """,
                (bg, comp),
            )
            st = cur.fetchone()
            stock = int(st["units_available"]) if st else 0
            if st and st.get("is_synthetic"):
                has_synthetic = True

            gap = round(stock - expected, 1)
            if expected > 0 and stock < expected:
                status = "SHORTAGE"
            elif expected > 0 and stock < expected * 1.2:
                status = "LOW"
            else:
                status = "OK"

            rows.append(
                {
                    "blood_group": bg,
                    "expected_demand": expected,
                    "current_stock": stock,
                    "gap": gap,
                    "status": status,
                    "weeks_used": len(series),
                }
            )
    finally:
        cur.close()
        db.close()

    total_demand = round(sum(r["expected_demand"] for r in rows), 1)
    total_stock = sum(r["current_stock"] for r in rows)
    shortages = sum(1 for r in rows if r["status"] == "SHORTAGE")

    return {
        "component": comp,
        "window_weeks": int(window_weeks),
        "rows": rows,
        "total_expected_demand": total_demand,
        "total_current_stock": total_stock,
        "shortage_groups": shortages,
        "is_synthetic": has_synthetic,
        "method": "Weighted moving average over recent weekly history",
    }
