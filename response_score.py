"""
Feature 6: Donor Response Prediction (Transparent Statistical Estimate).

Formula (from the `alerts` table, counting each alert ONCE):
  - Donors who arrived or donated are ALSO counted as `accepted`.
  - reply_chance   = (accepted + 1) / (accepted + declined + expired + 2)
  - turn_up_chance = (arrived_or_donated + 1) / (accepted + 2)
  - combined       = reply_chance * turn_up_chance
  - past_response  = combined / (combined + 0.25)
      -> Brand-new donor (0 alerts): reply=0.5, turn_up=0.5, combined=0.25, past_response=0.5000
      -> Strictly monotonic across [0, 1] so reliable donors always outrank unreliable ones.

Labeled strictly as "estimate from past alerts" (NOT AI).
Shown to the coordinator only (never to donors or public pages).
"""

from flask import Blueprint, session

from db import get_db

response_bp = Blueprint("response_score", __name__)


def compute_counts_from_rows(alert_rows: list[dict]) -> dict:
    """
    Count each alert row ONCE using mutually-exclusive outcome buckets,
    while counting ARRIVED/DONATED rows as `accepted` as well.
    """
    accepted = 0
    declined = 0
    expired = 0
    arrived_or_donated = 0

    for row in alert_rows:
        status = (row.get("status") or "").strip().upper()
        resp = (row.get("response") or "").strip().upper()
        has_arrived = bool(row.get("arrived_at")) or bool(row.get("donated_at")) or status in ("ARRIVED", "DONATED")

        if has_arrived:
            arrived_or_donated += 1
            accepted += 1
        elif status == "ACCEPTED" or resp == "YES":
            accepted += 1
        elif status == "DECLINED" or resp == "NO":
            declined += 1
        elif status == "EXPIRED":
            expired += 1
        # Pending SENT alerts are not yet outcomes and are not counted.

    return {
        "accepted": accepted,
        "declined": declined,
        "expired": expired,
        "arrived_or_donated": arrived_or_donated,
    }


def calculate_estimate(alert_rows: list[dict]) -> dict:
    """Compute reply_chance, turn_up_chance, and scaled past_response score."""
    c = compute_counts_from_rows(alert_rows)
    accepted = c["accepted"]
    declined = c["declined"]
    expired = c["expired"]
    arrived_or_donated = c["arrived_or_donated"]

    reply_chance = (accepted + 1) / (accepted + declined + expired + 2)
    turn_up_chance = (arrived_or_donated + 1) / (accepted + 2)
    raw_product = reply_chance * turn_up_chance
    # Monotonic rescale so a brand-new donor (raw_product = 0.25) scores exactly 0.5
    past_response = raw_product / (raw_product + 0.25)

    return {
        **c,
        "total_outcomes": accepted + declined + expired,
        "reply_chance": round(reply_chance, 4),
        "turn_up_chance": round(turn_up_chance, 4),
        "raw_product": round(raw_product, 4),
        "past_response": round(past_response, 4),
        "label": "estimate from past alerts",
    }


def get_donor_estimate(donor_id: int, cur=None) -> dict:
    """Fetch a single donor's estimate from the `alerts` table."""
    owns = cur is None
    db = None
    if owns:
        db = get_db()
        cur = db.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT status, response, arrived_at, donated_at FROM alerts WHERE donor_id = %s",
            (int(donor_id),),
        )
        rows = cur.fetchall()
        return calculate_estimate(rows)
    finally:
        if owns:
            cur.close()
            db.close()


def get_all_donor_estimates(donor_ids: list[int] | None = None) -> dict[int, dict]:
    """Batch-fetch estimates for coordinator dashboard display."""
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        cur.execute("SELECT donor_id, status, response, arrived_at, donated_at FROM alerts")
        grouped: dict[int, list[dict]] = {}
        for r in cur.fetchall():
            grouped.setdefault(int(r["donor_id"]), []).append(r)

        if donor_ids is None:
            return {did: calculate_estimate(rows) for did, rows in grouped.items()}
        return {int(did): calculate_estimate(grouped.get(int(did), [])) for did in donor_ids}
    finally:
        cur.close()
        db.close()


@response_bp.app_context_processor
def inject_response_estimates():
    """Expose donor response estimates STRICTLY to authenticated coordinators."""
    def compute_donor_estimates(donors):
        if not session.get("admin"):
            return {}
        ids = [int(d["id"]) for d in (donors or []) if d.get("id") is not None]
        return get_all_donor_estimates(ids)

    return {"compute_donor_estimates": compute_donor_estimates}
