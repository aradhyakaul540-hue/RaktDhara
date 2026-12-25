"""
Feature 3: Rule-Based Fraud & Duplicate Detection (Demo).

Rules ONLY (limits configured in config.FRAUD_LIMITS):
  1. Same (blood_group, component, hospital) within 24 hours.
  2. Same requester contact (phone or email) with 3 or more requests in 24 hours.
  3. Units above configured limit (`max_units_before_flag`).

SAFETY GUARANTEE:
- Never deletes, rejects, or blocks any blood request.
- Verification remains strictly with the blood centre coordinator.
"""

from datetime import datetime, timedelta
from flask import Blueprint, session

import config
from db import get_db, parse_dt

fraud_bp = Blueprint("fraud", __name__)


def _norm(val) -> str:
    return (str(val or "")).strip().lower()


def _norm_phone(val) -> str:
    digits = "".join(ch for ch in str(val or "") if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else digits


def evaluate_requests(requests_list: list[dict]) -> dict[int, list[str]]:
    """
    Evaluate all requests against deterministic duplicate/anomaly rules.
    Returns {request_id: [list of human-readable flag reasons]} for flagged rows only.
    """
    limits = config.FRAUD_LIMITS
    dup_win = timedelta(hours=limits["duplicate_window_hours"])
    rate_win = timedelta(hours=limits["rate_window_hours"])
    rate_limit = int(limits["contact_rate_limit"])
    max_units = int(limits["max_units_before_flag"])

    parsed = []
    for req in requests_list:
        parsed.append(
            {
                "id": int(req["id"]),
                "ticket_id": req.get("ticket_id", ""),
                "blood_group": (req.get("blood_group") or "").strip().upper(),
                "component": (req.get("component") or "WHOLE_BLOOD").strip().upper(),
                "hospital": _norm(req.get("hospital") or req.get("location")),
                "phone": _norm_phone(req.get("phone")),
                "email": _norm(req.get("email")),
                "units": int(req.get("units") or 1),
                "created_at": parse_dt(req.get("created_at")) or datetime.min,
            }
        )

    flags: dict[int, list[str]] = {}

    for item in parsed:
        reasons: list[str] = []

        # Rule 1: Same blood group + component + hospital within 24h
        dup_matches = []
        for other in parsed:
            if other["id"] == item["id"]:
                continue
            if (
                other["blood_group"] == item["blood_group"]
                and other["component"] == item["component"]
                and other["hospital"]
                and other["hospital"] == item["hospital"]
                and abs(item["created_at"] - other["created_at"]) <= dup_win
            ):
                dup_matches.append(other["ticket_id"] or f"#{other['id']}")
        if dup_matches:
            reasons.append(
                f"Possible duplicate: same {item['blood_group']} {item['component']} at this hospital within "
                f"{limits['duplicate_window_hours']}h (matches {', '.join(sorted(dup_matches))})."
            )

        # Rule 2: Same requester contact (phone or email) with >= 3 requests in 24h
        phone_hits = 0
        email_hits = 0
        for other in parsed:
            if abs(item["created_at"] - other["created_at"]) <= rate_win:
                if item["phone"] and other["phone"] == item["phone"]:
                    phone_hits += 1
                if item["email"] and other["email"] == item["email"]:
                    email_hits += 1
        if phone_hits >= rate_limit or email_hits >= rate_limit:
            max_hits = max(phone_hits, email_hits)
            reasons.append(
                f"High frequency: same requester contact submitted {max_hits} requests within "
                f"{limits['rate_window_hours']}h (limit: {rate_limit})."
            )

        # Rule 3: Units above configured threshold
        if item["units"] > max_units:
            reasons.append(
                f"High units requested: {item['units']} units exceeds normal limit of {max_units}."
            )

        if reasons:
            flags[item["id"]] = reasons

    return flags


@fraud_bp.app_context_processor
def inject_fraud_helper():
    """Expose `compute_fraud_flags(reqs)` only inside authenticated coordinator sessions."""
    def compute_fraud_flags(reqs):
        if not session.get("admin"):
            return {}
        return evaluate_requests(reqs or [])

    return {"compute_fraud_flags": compute_fraud_flags}


def seed_fake_requests(now: datetime | None = None) -> int:
    """
    Idempotently seed 6 fake demo requests including 2 planted repeats.
    Strictly made-up data; deletes or rejects nothing.
    """
    base = (now or datetime.now()).replace(microsecond=0)
    rows = [
        # Normal request #1 (no repeat, 1 unit, unique contact)
        ("TKT-FRD-NORM1", "Fake Requester One", "B+", "WHOLE_BLOOD", 1, "Demo City Hospital", "9001000001", "fake1@example.invalid", base - timedelta(hours=10)),
        # Normal request #2 (no repeat, 2 units, unique contact)
        ("TKT-FRD-NORM2", "Fake Requester Two", "AB+", "PRBC", 2, "Demo North Clinic", "9001000002", "fake2@example.invalid", base - timedelta(hours=8)),
        # Normal request #3 (base for planted repeat A)
        ("TKT-FRD-BASEA", "Fake Requester Three", "O-", "WHOLE_BLOOD", 1, "Demo Central Hospital", "9001000003", "fake3@example.invalid", base - timedelta(hours=5)),
        # Planted repeat #1 (same O- WHOLE_BLOOD at Demo Central Hospital within 24h)
        ("TKT-FRD-REPTA", "Fake Requester Three Alt", "O-", "WHOLE_BLOOD", 1, "Demo Central Hospital", "9001000004", "fake4@example.invalid", base - timedelta(hours=3)),
        # Normal request #4 (base for planted repeat B)
        ("TKT-FRD-BASEB", "Fake Requester Five", "A+", "PRBC", 2, "Demo East Hospital", "9001000005", "fake5@example.invalid", base - timedelta(hours=4)),
        # Planted repeat #2 (same A+ PRBC at Demo East Hospital within 24h)
        ("TKT-FRD-REPTB", "Fake Requester Six", "A+", "PRBC", 2, "Demo East Hospital", "9001000006", "fake6@example.invalid", base - timedelta(hours=1)),
    ]

    db = get_db()
    cur = db.cursor()
    inserted = 0
    try:
        for ticket, name, bg, comp, units, hosp, phone, email, created in rows:
            cur.execute("SELECT id FROM blood_requests WHERE ticket_id = %s", (ticket,))
            if cur.fetchone():
                continue
            cur.execute(
                """
                INSERT INTO blood_requests
                (ticket_id, requester_name, blood_group, component, units, hospital, location,
                 phone, email, message, status, created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'Fake demo request for duplicate review.','PENDING_VERIFICATION',%s)
                """,
                (ticket, name, bg, comp, units, hosp, hosp, phone, email, created),
            )
            inserted += 1
        db.commit()
    finally:
        cur.close()
        db.close()
    return inserted


if __name__ == "__main__":
    n = seed_fake_requests()
    print(f"✅ Seeded {n} new fake requests (total 6 fraud-demo requests with 2 planted repeats).")
