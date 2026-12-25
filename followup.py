"""
Phase 4: Post-Donation Follow-up.

Rules:
- Triggered ONLY when blood centre staff explicitly mark a donation as "donated".
- Immediately: bilingual Hindi + English thank-you and aftercare text (from config.py,
  marked PENDING BLOOD CENTRE APPROVAL).
- Next day: "Are you feeling all right?" with signed single-use YES/NO links.
  A "No" shows the blood centre's contact number and flags staff. ZERO AI medical advice.
- Sets next eligible donation date (90 days men / 120 days women from config.py) and
  sends AT MOST ONE reminder when that date arrives.
"""

from datetime import date, datetime, timedelta

import config
from db import get_db, parse_date
from matching import next_eligible_donation_date
from outbox import send_message
from tokens import create_action_token


def mark_donated(
    donor_id: int,
    donated_date: date | None = None,
    alert_id: int | None = None,
    appointment_id: int | None = None,
    now: datetime | None = None,
) -> dict:
    """
    Staff-only action marking a donor as having donated.
    Creates follow-up record, updates donor eligibility date, sends bilingual aftercare.
    """
    now = now or datetime.now()
    donated_date = donated_date or now.date()

    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        db.begin_immediate()
        cur.execute("SELECT * FROM donors WHERE id = %s", (donor_id,))
        donor = cur.fetchone()
        if not donor:
            db.rollback()
            return {"ok": False, "error": "donor_not_found"}

        next_eligible = next_eligible_donation_date(donated_date, donor.get("gender"))

        cur.execute(
            "UPDATE donors SET last_donation_date = %s WHERE id = %s",
            (donated_date, donor_id),
        )
        if alert_id:
            cur.execute(
                "UPDATE alerts SET status = 'DONATED', donated_at = %s WHERE id = %s",
                (now, int(alert_id)),
            )
        if appointment_id:
            cur.execute(
                "UPDATE appointments SET status = 'DONATED', updated_at = %s WHERE id = %s",
                (now, int(appointment_id)),
            )

        cur.execute(
            """
            INSERT INTO followups
            (donor_id, donor_email, alert_id, appointment_id, donated_date, next_eligible_date, aftercare_sent_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (donor_id, donor["email"], alert_id, appointment_id, donated_date, next_eligible, now),
        )
        followup_id = int(cur.lastrowid)

        body = (
            f"Dear {donor['full_name']},\n\n"
            f"{config.AFTERCARE_TEXT['en']}\n\n"
            "----------------------------------------\n\n"
            f"{config.AFTERCARE_TEXT['hi']}\n\n"
            f"Next estimated eligible date (subject to screening): {next_eligible}\n"
            f"Approval status: {config.APPROVAL_STATUS}"
        )
        send_message(
            donor["email"],
            "Thank You for Donating Blood / रक्तदान के लिए धन्यवाद",
            body,
            category="AFTERCARE",
            db=db,
        )
        db.commit()
        return {
            "ok": True,
            "followup_id": followup_id,
            "donor_id": donor_id,
            "donated_date": donated_date.isoformat(),
            "next_eligible_date": next_eligible.isoformat() if next_eligible else None,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()


def send_due_checkins(today: date | None = None, force: bool = False) -> list[dict]:
    """
    Send next-day 'Are you feeling all right?' check-in with signed single-use YES/NO links.
    If force=True (demo button), sends immediately for any unsent followup.
    """
    today = today or date.today()
    now = datetime.now()
    db = get_db()
    cur = db.cursor(dictionary=True)
    sent = []
    try:
        db.begin_immediate()
        cur.execute("SELECT f.*, d.full_name FROM followups f JOIN donors d ON f.donor_id = d.id WHERE f.checkin_sent_at IS NULL")
        rows = cur.fetchall()
        for row in rows:
            don_date = parse_date(row["donated_date"])
            if not force and don_date and (today - don_date) < timedelta(days=1):
                continue

            yes_tok = create_action_token(
                "FOLLOWUP_CHECKIN",
                {"followup_id": row["id"], "donor_id": row["donor_id"], "response": "YES"},
                max_age_seconds=7 * 86400,
                db=db,
            )
            no_tok = create_action_token(
                "FOLLOWUP_CHECKIN",
                {"followup_id": row["id"], "donor_id": row["donor_id"], "response": "NO"},
                max_age_seconds=7 * 86400,
                db=db,
            )
            yes_url = f"{config.BASE_URL}/followup/checkin?token={yes_tok}"
            no_url = f"{config.BASE_URL}/followup/checkin?token={no_tok}"

            body = (
                f"Dear {row['full_name']},\n\n"
                f"{config.CHECKIN_MESSAGE['en']}\n"
                f"{config.CHECKIN_MESSAGE['hi']}\n\n"
                f"YES, I am feeling well / हाँ, मैं ठीक हूँ: {yes_url}\n"
                f"NO, I need assistance / नहीं, मुझे सहायता चाहिए: {no_url}\n\n"
                f"(Blood Centre contact: {config.BLOOD_CENTRE_NAME}, {config.BLOOD_CENTRE_PHONE})"
            )
            send_message(
                row["donor_email"],
                "Next-Day Check-In / स्वास्थ्य जानकारी — RaktDhara",
                body,
                category="CHECKIN",
                links=[
                    {"label": "Yes, feeling well", "url": yes_url, "style": "success"},
                    {"label": "No, contact blood centre", "url": no_url, "style": "danger"},
                ],
                db=db,
            )
            cur.execute("UPDATE followups SET checkin_sent_at = %s WHERE id = %s", (now, row["id"]))
            sent.append({"followup_id": row["id"], "donor_email": row["donor_email"]})
        db.commit()
        return sent
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()


def record_checkin_response(followup_id: int, response: str, now: datetime | None = None) -> dict:
    """
    Record YES/NO check-in answer.
    On NO: flags staff and returns blood centre contact info. ZERO AI medical advice.
    """
    now = now or datetime.now()
    resp = response.upper()
    if resp not in ("YES", "NO"):
        return {"ok": False, "error": "invalid_response"}

    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        db.begin_immediate()
        cur.execute("SELECT f.*, d.full_name FROM followups f JOIN donors d ON f.donor_id = d.id WHERE f.id = %s", (followup_id,))
        row = cur.fetchone()
        if not row:
            db.rollback()
            return {"ok": False, "error": "followup_not_found"}

        staff_flagged = 1 if resp == "NO" else 0
        cur.execute(
            """
            UPDATE followups
            SET checkin_response = %s, checkin_responded_at = %s, staff_flagged = %s
            WHERE id = %s
            """,
            (resp, now, staff_flagged, followup_id),
        )
        if resp == "NO":
            send_message(
                config.ADMIN_EMAIL or "coordinator@example.org",
                f"STAFF FLAG: Donor reported not feeling well (Follow-up #{followup_id})",
                (
                    f"Donor {row['full_name']} ({row['donor_email']}) answered NO to the next-day "
                    f"check-in after donating on {row['donated_date']}. "
                    "Please have blood centre staff follow up directly. "
                    "(No AI medical advice was given.)"
                ),
                category="STAFF_FLAG",
                db=db,
            )
        db.commit()
        return {
            "ok": True,
            "followup_id": followup_id,
            "response": resp,
            "staff_flagged": bool(staff_flagged),
            "blood_centre_name": config.BLOOD_CENTRE_NAME,
            "blood_centre_phone": config.BLOOD_CENTRE_PHONE,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()


def send_due_eligibility_reminders(today: date | None = None) -> list[dict]:
    """Send AT MOST ONE eligibility reminder when next_eligible_date arrives."""
    today = today or date.today()
    now = datetime.now()
    db = get_db()
    cur = db.cursor(dictionary=True)
    sent = []
    try:
        db.begin_immediate()
        cur.execute(
            """
            SELECT f.*, d.full_name FROM followups f
            JOIN donors d ON f.donor_id = d.id
            WHERE f.eligibility_reminder_sent_at IS NULL
            """
        )
        for row in cur.fetchall():
            elig = parse_date(row["next_eligible_date"])
            if not elig or today < elig:
                continue
            body = (
                f"Dear {row['full_name']},\n\n"
                f"{config.ELIGIBILITY_REMINDER_TEXT['en']}\n\n"
                f"{config.ELIGIBILITY_REMINDER_TEXT['hi']}\n\n"
                f"Book a slot: {config.BASE_URL}/appointments\n"
                f"Status: {config.APPROVAL_STATUS}"
            )
            send_message(
                row["donor_email"],
                "You May Be Eligible to Donate Again / पुनः रक्तदान अनुस्मारक",
                body,
                category="ELIGIBILITY_REMINDER",
                links=[{"label": "Book Appointment", "url": f"{config.BASE_URL}/appointments", "style": "primary"}],
                db=db,
            )
            cur.execute(
                "UPDATE followups SET eligibility_reminder_sent_at = %s WHERE id = %s",
                (now, row["id"]),
            )
            sent.append({"followup_id": row["id"], "donor_email": row["donor_email"]})
        db.commit()
        return sent
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()
