"""
Phase 1: Rule-based Donor Matching & Continuous Wave Re-matching Engine.

Design guarantees:
- Matching runs ONLY after a coordinator verifies the request (status VERIFIED/MATCHING
  and verified_by is non-empty).
- Hard filters are strict deterministic rules (never AI).
- Platelet and plasma requests are routed to the coordinator (no automated donor alerts).
- Wave state is persisted in `blood_requests` and `alerts` so restarts never lose state
  or send duplicate alerts.
- Outgoing messages go to the Demo Outbox when DEMO_MODE=1.
"""

from datetime import date, datetime, timedelta
import math

import config
from db import get_db, parse_date, parse_dt
from outbox import send_message
from tokens import create_action_token


def get_compatible_donor_groups(receiver_group: str | None) -> list[str]:
    """Return donor blood groups whose red cells can be transfused TO receiver_group."""
    rg = (receiver_group or "").strip().upper()
    rule = config.COMPATIBILITY.get(rg)
    if not rule:
        return []
    return list(rule["receive_from"])


def get_compatible_recipient_groups(donor_group: str | None) -> list[str]:
    """Return recipient blood groups that donor_group can DONATE red cells TO."""
    dg = (donor_group or "").strip().upper()
    rule = config.COMPATIBILITY.get(dg)
    if not rule:
        return []
    return list(rule["donate_to"])


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometers."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def min_donation_interval_days(gender: str | None) -> int:
    key = (gender or "").strip().lower()
    limits = config.ELIGIBILITY_LIMITS["whole_blood_interval_days"]
    if key == "male":
        return int(limits["male"])
    if key == "female":
        return int(limits["female"])
    return int(limits["other"])


def next_eligible_donation_date(last_donation_date, gender: str | None) -> date | None:
    d = parse_date(last_donation_date)
    if not d:
        return None
    return d + timedelta(days=min_donation_interval_days(gender))


def _past_response_score(donor_id: int, cur) -> float:
    """Neutral 0.5 for new donors; accepted/(accepted+declined+expired) for returning donors."""
    cur.execute(
        """
        SELECT status, response FROM alerts
        WHERE donor_id = %s AND status IN ('ACCEPTED', 'DECLINED', 'EXPIRED', 'ARRIVED', 'DONATED')
        """,
        (donor_id,),
    )
    rows = cur.fetchall()
    if not rows:
        return config.NEW_DONOR_PAST_RESPONSE
    positive = sum(
        1 for r in rows if (r.get("response") == "YES" or r.get("status") in ("ACCEPTED", "ARRIVED", "DONATED"))
    )
    return positive / len(rows)


def _rest_score(last_alerted_at, now: datetime) -> float:
    """0.0 at 24h cooldown boundary, scaling smoothly to 1.0 after 7+ days without an alert."""
    dt = parse_dt(last_alerted_at)
    if not dt:
        return 1.0
    hours = max(0.0, (now - dt).total_seconds() / 3600.0)
    cooldown = float(config.ALERT_COOLDOWN_HOURS)
    if hours < cooldown:
        return 0.0
    # Full rest score after 168 hours (7 days)
    return min(1.0, (hours - cooldown) / (168.0 - cooldown))


def is_donor_hard_eligible(
    donor: dict,
    req: dict,
    already_alerted_ids: set[int],
    now: datetime,
    radius_km: float,
) -> tuple[bool, float | None, str]:
    """
    Apply strict rule-based hard filters.
    Returns (eligible, distance_km_or_None, reason_if_excluded).
    """
    comp = (req.get("component") or "WHOLE_BLOOD").strip().upper()
    if comp not in config.RED_CELL_COMPONENTS:
        return False, None, "non_red_cell_component"

    compatible = get_compatible_donor_groups(req.get("blood_group"))
    if (donor.get("blood_group") or "").strip().upper() not in compatible:
        return False, None, "incompatible_blood_group"

    if not donor.get("verified"):
        return False, None, "unverified"
    if not donor.get("available"):
        return False, None, "unavailable"

    today = now.date()
    deferred = parse_date(donor.get("deferred_until"))
    if deferred and deferred >= today:
        return False, None, "deferred"

    last_don = parse_date(donor.get("last_donation_date"))
    if last_don:
        days_since = (today - last_don).days
        req_days = min_donation_interval_days(donor.get("gender"))
        if days_since < req_days:
            return False, None, f"interval_not_met_{days_since}d<{req_days}d"

    if int(donor["id"]) in already_alerted_ids:
        return False, None, "already_alerted_for_request"

    last_alert = parse_dt(donor.get("last_alerted_at"))
    if last_alert and (now - last_alert) < timedelta(hours=config.ALERT_COOLDOWN_HOURS):
        return False, None, "alert_cooldown_24h"

    # Radius check (if request has coordinates)
    req_lat, req_lng = req.get("latitude"), req.get("longitude")
    d_lat, d_lng = donor.get("latitude"), donor.get("longitude")
    dist_km = None
    if req_lat is not None and req_lng is not None:
        if d_lat is None or d_lng is None:
            return False, None, "missing_donor_coordinates"
        dist_km = haversine_km(float(req_lat), float(req_lng), float(d_lat), float(d_lng))
        if dist_km > float(radius_km):
            return False, dist_km, f"outside_radius_{dist_km:.1f}km>{radius_km}km"

    return True, dist_km, "ok"


def score_donor(
    donor: dict,
    req: dict,
    dist_km: float | None,
    radius_km: float,
    past_response: float,
    now: datetime,
) -> float:
    """Weighted linear score using weights from config.MATCH_WEIGHTS."""
    w = config.MATCH_WEIGHTS
    if dist_km is None:
        nearness = 0.5  # neutral when coordinates were not provided
    else:
        max_r = float(radius_km) if radius_km > 0 else 50.0
        nearness = max(0.0, min(1.0, 1.0 - (dist_km / max_r)))

    same_group = (
        1.0
        if (donor.get("blood_group") or "").strip().upper()
        == (req.get("blood_group") or "").strip().upper()
        else 0.0
    )
    rest = _rest_score(donor.get("last_alerted_at"), now)

    return round(
        w["nearness"] * nearness
        + w["past_response"] * past_response
        + w["same_group"] * same_group
        + w["rest_since_last_alert"] * rest,
        4,
    )


def find_ranked_candidates(req: dict, radius_km: float, cur, now: datetime | None = None) -> list[dict]:
    """Return all hard-eligible donors within radius_km, sorted highest score first."""
    now = now or datetime.now()
    cur.execute("SELECT donor_id FROM alerts WHERE request_id = %s", (req["id"],))
    already_alerted = {int(r["donor_id"]) for r in cur.fetchall()}

    cur.execute("SELECT * FROM donors WHERE verified = 1 AND available = 1")
    all_donors = cur.fetchall()

    candidates = []
    for d in all_donors:
        ok, dist_km, _ = is_donor_hard_eligible(d, req, already_alerted, now, radius_km)
        if not ok:
            continue
        pr = _past_response_score(int(d["id"]), cur)
        sc = score_donor(d, req, dist_km, radius_km, pr, now)
        candidates.append(
            {
                "donor": d,
                "distance_km": dist_km,
                "past_response": pr,
                "score": sc,
            }
        )

    candidates.sort(key=lambda c: (-c["score"], c["distance_km"] if c["distance_km"] is not None else 9999.0))
    return candidates


def verify_request(req_id: int, coordinator: str, now: datetime | None = None) -> dict:
    """
    Coordinator verifies a blood request.
    - Platelet/Plasma requests are NOT auto-matched; routed to coordinator review.
    - Red-cell requests immediately start Wave 1 matching.
    """
    now = now or datetime.now()
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        db.begin_immediate()
        cur.execute("SELECT * FROM blood_requests WHERE id = %s", (req_id,))
        req = cur.fetchone()
        if not req:
            db.rollback()
            return {"ok": False, "error": "request_not_found"}

        comp = (req.get("component") or "WHOLE_BLOOD").strip().upper()
        if comp not in config.RED_CELL_COMPONENTS:
            cur.execute(
                """
                UPDATE blood_requests
                SET status = 'ESCALATED', verified_by = %s, verified_at = %s,
                    escalated_at = %s, escalation_reason = %s
                WHERE id = %s
                """,
                (
                    coordinator,
                    now,
                    now,
                    f"{comp} requests are handled directly by the blood centre coordinator.",
                    req_id,
                ),
            )
            send_message(
                config.ADMIN_EMAIL or "coordinator@example.org",
                f"Coordinator Review Needed: {comp} ({req['ticket_id']})",
                (
                    f"Request {req['ticket_id']} is for component {comp} "
                    f"({req.get('units', 1)} unit(s), {req['blood_group']}) at "
                    f"{req.get('hospital') or req.get('location')}. "
                    "Automated red-cell matching was skipped per blood centre rules."
                ),
                category="ESCALATION",
                db=db,
            )
            db.commit()
            return {"ok": True, "status": "ESCALATED", "alerts_sent": 0, "reason": "non_red_cell_component"}

        cur.execute(
            """
            UPDATE blood_requests
            SET status = 'VERIFIED', verified_by = %s, verified_at = %s,
                current_radius_km = %s, current_wave = 0
            WHERE id = %s
            """,
            (coordinator, now, config.MATCH_RADIUS_STEPS_KM[0], req_id),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()

    return advance_request_wave(req_id, now=now, force_next=True)


def _count_accepted(request_id: int, cur) -> int:
    cur.execute(
        """
        SELECT COUNT(*) AS cnt FROM alerts
        WHERE request_id = %s AND (response = 'YES' OR status IN ('ACCEPTED', 'ARRIVED', 'DONATED'))
        """,
        (request_id,),
    )
    return int(cur.fetchone()["cnt"])


def _count_pending(request_id: int, cur) -> int:
    cur.execute(
        "SELECT COUNT(*) AS cnt FROM alerts WHERE request_id = %s AND status = 'SENT'",
        (request_id,),
    )
    return int(cur.fetchone()["cnt"])


def advance_request_wave(request_id: int, now: datetime | None = None, force_next: bool = False) -> dict:
    """
    Core persistent wave state machine for a single verified request:
    1. Stop if closed/fulfilled/expired/unverified/non-red-cell.
    2. Expire timed-out SENT alerts.
    3. Stop if accepted >= units_needed -> mark FULFILLED.
    4. If active SENT alerts remain and wave timer hasn't expired (and not force_next), wait.
    5. Try current radius, then widen 10 -> 25 -> 50 km.
    6. Alert top (3 * units_still_needed) donors via signed single-use tokens + demo outbox.
    7. If no eligible donors remain even at max radius -> mark ESCALATED and notify coordinator.
    """
    now = now or datetime.now()
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        db.begin_immediate()
        cur.execute("SELECT * FROM blood_requests WHERE id = %s", (request_id,))
        req = cur.fetchone()
        if not req:
            db.rollback()
            return {"ok": False, "error": "request_not_found"}

        status = (req.get("status") or "").upper()
        if status in ("CLOSED", "FULFILLED", "EXPIRED", "ESCALATED"):
            db.commit()
            return {"ok": True, "status": status, "alerts_sent": 0}

        # Never alert for unverified requests!
        if status not in ("VERIFIED", "MATCHING") or not req.get("verified_by"):
            db.commit()
            return {"ok": False, "error": "request_not_verified", "status": status, "alerts_sent": 0}

        # Component rule check
        comp = (req.get("component") or "WHOLE_BLOOD").strip().upper()
        if comp not in config.RED_CELL_COMPONENTS:
            db.commit()
            return {"ok": False, "error": "non_red_cell_component", "alerts_sent": 0}

        # Deadline check
        needed_by = parse_dt(req.get("needed_by"))
        if needed_by and now >= needed_by:
            cur.execute(
                "UPDATE blood_requests SET status = 'EXPIRED', closed_at = %s WHERE id = %s",
                (now, request_id),
            )
            send_message(
                config.ADMIN_EMAIL or "coordinator@example.org",
                f"Request Expired: {req['ticket_id']}",
                f"Request {req['ticket_id']} passed its needed-by deadline ({needed_by}).",
                category="ESCALATION",
                db=db,
            )
            db.commit()
            return {"ok": True, "status": "EXPIRED", "alerts_sent": 0}

        # Expire any timed-out SENT alerts
        cur.execute("SELECT id, expires_at FROM alerts WHERE request_id = %s AND status = 'SENT'", (request_id,))
        expired_now = 0
        for al in cur.fetchall():
            exp = parse_dt(al["expires_at"])
            if exp and now >= exp:
                cur.execute(
                    "UPDATE alerts SET status = 'EXPIRED', responded_at = %s WHERE id = %s AND status = 'SENT'",
                    (now, al["id"]),
                )
                expired_now += 1

        units_needed = max(1, int(req.get("units") or 1))
        accepted = _count_accepted(request_id, cur)
        if accepted >= units_needed:
            cur.execute(
                "UPDATE blood_requests SET status = 'FULFILLED', closed_at = %s, next_wave_at = NULL WHERE id = %s",
                (now, request_id),
            )
            db.commit()
            return {"ok": True, "status": "FULFILLED", "alerts_sent": 0, "accepted": accepted}

        pending = _count_pending(request_id, cur)
        next_wave_at = parse_dt(req.get("next_wave_at"))
        if pending > 0 and not force_next and expired_now == 0 and next_wave_at and now < next_wave_at:
            db.commit()
            return {"ok": True, "status": req["status"], "alerts_sent": 0, "waiting": True}

        units_remaining = units_needed - accepted
        target_batch = config.ALERTS_PER_UNIT_MULTIPLIER * units_remaining
        # If force_next was triggered by a decline, send enough replacements to top up wave
        to_send_count = max(1, target_batch - pending) if force_next and pending > 0 else target_batch

        radii = list(config.MATCH_RADIUS_STEPS_KM)
        current_radius = int(req.get("current_radius_km") or radii[0])
        if current_radius not in radii:
            current_radius = radii[0]
        start_idx = radii.index(current_radius)

        chosen = []
        chosen_radius = current_radius
        for r_km in radii[start_idx:]:
            candidates = find_ranked_candidates(req, r_km, cur, now=now)
            if candidates:
                chosen = candidates[:to_send_count]
                chosen_radius = r_km
                break

        if not chosen:
            if pending > 0:
                # Wait for currently pending donors to respond or time out
                db.commit()
                return {"ok": True, "status": "MATCHING", "alerts_sent": 0, "waiting": True}

            cur.execute(
                """
                UPDATE blood_requests
                SET status = 'ESCALATED', escalated_at = %s,
                    escalation_reason = 'No eligible donors left within 50 km.',
                    next_wave_at = NULL
                WHERE id = %s
                """,
                (now, request_id),
            )
            send_message(
                config.ADMIN_EMAIL or "coordinator@example.org",
                f"ESCALATED — No Eligible Donors ({req['ticket_id']})",
                (
                    f"No more eligible compatible donors were found within {radii[-1]} km for "
                    f"{req['ticket_id']} ({req['blood_group']}, {units_remaining} unit(s) still needed) "
                    f"at {req.get('hospital') or req.get('location')}. Please coordinate manually."
                ),
                category="ESCALATION",
                db=db,
            )
            db.commit()
            return {"ok": True, "status": "ESCALATED", "alerts_sent": 0, "expired_alerts": expired_now}

        wave = int(req.get("current_wave") or 0) + 1
        wave_ttl = config.MATCH_WAVE_TIMEOUT_SECONDS
        expires_at = now + timedelta(seconds=wave_ttl)
        sent_alerts = []

        for item in chosen:
            donor = item["donor"]
            dist_km = item["distance_km"]
            score = item["score"]

            cur.execute(
                """
                INSERT INTO alerts
                (request_id, donor_id, donor_email, wave, radius_km, score, sent_at, expires_at, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'SENT')
                """,
                (request_id, donor["id"], donor["email"], wave, chosen_radius, score, now, expires_at),
            )
            alert_id = cur.lastrowid

            # Update donor cooldown timestamp
            cur.execute(
                "UPDATE donors SET last_alerted_at = %s WHERE id = %s",
                (now, donor["id"]),
            )

            # Signed, expiring, single-use tokens for Accept and Decline
            token_ttl = max(config.TOKEN_MAX_AGE_SECONDS, wave_ttl * 4)
            accept_token = create_action_token(
                "ALERT_RESPONSE",
                {"alert_id": alert_id, "request_id": request_id, "donor_id": donor["id"], "donor_email": donor["email"], "response": "YES"},
                max_age_seconds=token_ttl,
                db=db,
            )
            decline_token = create_action_token(
                "ALERT_RESPONSE",
                {"alert_id": alert_id, "request_id": request_id, "donor_id": donor["id"], "donor_email": donor["email"], "response": "NO"},
                max_age_seconds=token_ttl,
                db=db,
            )
            accept_url = f"{config.BASE_URL}/accept_request?token={accept_token}"
            decline_url = f"{config.BASE_URL}/decline_request?token={decline_token}"

            dist_text = f"{dist_km:.1f} km away" if dist_km is not None else "Distance unavailable"
            hospital_label = req.get("hospital") or req.get("location")
            body = (
                f"Dear {donor['full_name']},\n\n"
                f"Blood request {req['ticket_id']} needs {units_remaining} unit(s) of "
                f"{req['blood_group']} ({comp}).\n"
                f"Hospital/Place: {hospital_label}\n"
                f"Distance: {dist_text} (Wave {wave}, radius {chosen_radius} km, match score {score:.2f})\n\n"
                "Please respond using one of the single-use links below "
                "(final medical fitness is always determined by the blood centre staff):\n\n"
                f"ACCEPT:  {accept_url}\n"
                f"DECLINE: {decline_url}\n"
            )
            send_message(
                donor["email"],
                f"Urgent Blood Request: {req['blood_group']} ({req['ticket_id']}) — Wave {wave}",
                body,
                category="ALERT",
                links=[
                    {"label": "Accept", "url": accept_url, "style": "success"},
                    {"label": "Decline", "url": decline_url, "style": "danger"},
                ],
                db=db,
            )
            sent_alerts.append({"alert_id": alert_id, "donor_id": donor["id"], "donor_email": donor["email"], "score": score, "distance_km": dist_km})

        cur.execute(
            """
            UPDATE blood_requests
            SET status = 'MATCHING', current_wave = %s, current_radius_km = %s, next_wave_at = %s
            WHERE id = %s
            """,
            (wave, chosen_radius, expires_at, request_id),
        )
        db.commit()
        return {
            "ok": True,
            "status": "MATCHING",
            "wave": wave,
            "radius_km": chosen_radius,
            "alerts_sent": len(sent_alerts),
            "alerts": sent_alerts,
            "expired_alerts": expired_now,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()


def handle_alert_response(payload: dict, expected_response: str, now: datetime | None = None) -> dict:
    """
    Record donor YES/NO from a validated single-use token.
    - Updates both `alerts` and legacy `donor_responses`.
    - On YES: checks if units_needed met -> FULFILLED.
    - On NO: immediately triggers the next wave donor WITHOUT manual action!
    """
    now = now or datetime.now()
    request_id = int(payload["request_id"])
    donor_id = int(payload["donor_id"])
    donor_email = payload["donor_email"]
    alert_id = payload.get("alert_id")
    response = expected_response.upper()

    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        db.begin_immediate()
        new_status = "ACCEPTED" if response == "YES" else "DECLINED"
        if alert_id:
            cur.execute(
                """
                UPDATE alerts
                SET response = %s, responded_at = %s, status = %s
                WHERE id = %s
                """,
                (response, now, new_status, int(alert_id)),
            )

        # Upsert legacy donor_responses table for backward compatibility
        cur.execute(
            "SELECT id FROM donor_responses WHERE request_id = %s AND donor_email = %s",
            (request_id, donor_email),
        )
        existing = cur.fetchone()
        if existing:
            cur.execute(
                "UPDATE donor_responses SET response = %s, responded_at = %s WHERE id = %s",
                (response, now, existing["id"]),
            )
        else:
            cur.execute(
                "INSERT INTO donor_responses (request_id, donor_email, response, responded_at) VALUES (%s, %s, %s, %s)",
                (request_id, donor_email, response, now),
            )

        cur.execute("SELECT full_name, blood_group FROM donors WHERE id = %s", (donor_id,))
        donor_row = cur.fetchone()
        cur.execute("SELECT * FROM blood_requests WHERE id = %s", (request_id,))
        req = cur.fetchone()

        if response == "YES" and req:
            send_message(
                req["email"],
                f"Donor Accepted — {req['ticket_id']}",
                (
                    f"A compatible donor ({donor_row['full_name'] if donor_row else 'Donor'}, "
                    f"{donor_row['blood_group'] if donor_row else ''}) has accepted your request "
                    f"{req['ticket_id']}. Please coordinate with the blood centre."
                ),
                category="NOTIFICATION",
                db=db,
            )

        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()

    if response == "NO":
        wave_result = advance_request_wave(request_id, now=now, force_next=True)
        return {"ok": True, "response": "NO", "request_id": request_id, "next_wave": wave_result}

    # Check if fulfilled
    wave_result = advance_request_wave(request_id, now=now, force_next=False)
    return {"ok": True, "response": "YES", "request_id": request_id, "request_status": wave_result.get("status")}


def process_all_active_waves(now: datetime | None = None) -> list[dict]:
    """Scheduled worker entry point: advance every VERIFIED / MATCHING request."""
    now = now or datetime.now()
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        cur.execute("SELECT id FROM blood_requests WHERE status IN ('VERIFIED', 'MATCHING') ORDER BY id ASC")
        ids = [int(r["id"]) for r in cur.fetchall()]
    finally:
        cur.close()
        db.close()

    return [advance_request_wave(rid, now=now) for rid in ids]
