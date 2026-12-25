"""
RaktDhara (Demo Version) — Flask application.

This app never decides medical fitness, never diagnoses, and never replaces
blood centre screening. All secrets and BASE_URL come from environment variables
via config.py. New domain logic lives in dedicated modules:
  - matching.py     (Phase 1: rule-based matching & persistent wave loop)
  - intake.py       (Phase 2: PII-stripped AI request intake)
  - appointments.py (Phase 3: stateless self-check, atomic booking & camp QR)
  - followup.py     (Phase 4: bilingual aftercare, next-day check-in & reminder)
"""

from datetime import date, datetime, timedelta
import os
import re
import secrets
import string
import uuid

from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import appointments as appt_mod
import config
from db import get_db, parse_dt
import followup as followup_mod
import intake as intake_mod
import matching as matching_mod
from outbox import get_outbox_messages, send_message
from tokens import consume_action_token

try:
    from apscheduler.schedulers.background import BackgroundScheduler
except ImportError:
    class BackgroundScheduler:
        def start(self):
            pass

        def scheduled_job(self, *_args, **_kwargs):
            def decorator(func):
                return func
            return decorator


app = Flask(__name__)
app.secret_key = config.SECRET_KEY

# Feature blueprints
from insights_routes import insights_bp
from fraud import fraud_bp
from helpdesk import helpdesk_bp
from slip_reader import slip_bp
from response_score import response_bp
app.register_blueprint(insights_bp)
app.register_blueprint(fraud_bp)
app.register_blueprint(helpdesk_bp)
app.register_blueprint(slip_bp)
app.register_blueprint(response_bp)

# Admin credentials (env-driven; ephemeral random password if unset in DEMO_MODE)
ADMIN_EMAIL = config.ADMIN_EMAIL
_RAW_ADMIN_PASSWORD = config.ADMIN_PASSWORD
if not _RAW_ADMIN_PASSWORD and config.DEMO_MODE:
    _RAW_ADMIN_PASSWORD = secrets.token_urlsafe(12)
    print(f"[DEMO MODE] ADMIN_PASSWORD not set. Generated ephemeral password for {ADMIN_EMAIL}: {_RAW_ADMIN_PASSWORD}")
ADMIN_PASSWORD_HASH = generate_password_hash(_RAW_ADMIN_PASSWORD) if _RAW_ADMIN_PASSWORD else ""

# Password-reset OTP store (in-memory demo fallback; registration OTPs live in DB)
otp_store: dict[str, dict] = {}


def generate_password(length: int = 12) -> str:
    alphabet = string.ascii_letters + string.digits + "@$!%*?&"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def generate_otp(digits: int = 6) -> str:
    return "".join(secrets.choice(string.digits) for _ in range(digits))


def send_otp_email(to_email: str, otp: str) -> bool:
    return send_message(
        to_email,
        "RaktDhara OTP",
        f"Your OTP for RaktDhara is {otp}. It expires in 10 minutes.",
        category="OTP",
    )


def send_registration_success_email(to_email: str, password: str) -> bool:
    body = (
        "Dear Donor,\n\n"
        "You have been verified on the RaktDhara portal.\n\n"
        f"Username: {to_email}\n"
        f"Temporary Password: {password}\n\n"
        "Please log in and change your password immediately.\n"
        f"Login here: {config.BASE_URL}/login\n"
    )
    return send_message(to_email, "Registration Verified — RaktDhara", body, category="ACCOUNT")


# Make config metadata available in templates
@app.context_processor
def inject_globals():
    return {
        "demo_mode": config.DEMO_MODE,
        "approval_status": config.APPROVAL_STATUS,
        "blood_centre_name": config.BLOOD_CENTRE_NAME,
        "blood_centre_phone": config.BLOOD_CENTRE_PHONE,
        "valid_blood_groups": config.VALID_BLOOD_GROUPS,
        "valid_components": config.VALID_COMPONENTS,
        "current_year": datetime.now().year,
    }


def _safe_float(val):
    try:
        return float(val) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _safe_int(val, default=1):
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


# ===========================================================================
# Public Home, Registration & Verification
# ===========================================================================
@app.route("/")
def home():
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        # Phase 0: NO requester names, phones, or emails on public notice board!
        cursor.execute(
            """
            SELECT ticket_id, blood_group, component, units, hospital, location, status, created_at
            FROM blood_requests
            ORDER BY created_at DESC LIMIT 5
            """
        )
        blood_requests = cursor.fetchall()
        for r in blood_requests:
            dt = parse_dt(r.get("created_at"))
            r["created_at_display"] = dt.strftime("%d %b %Y %H:%M") if dt else str(r.get("created_at") or "")
    finally:
        cursor.close()
        db.close()
    return render_template("register.html", blood_requests=blood_requests)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        data = request.form
        email = (data.get("email") or "").strip().lower()
        if not email:
            flash("Email is required.", "danger")
            return redirect(url_for("register"))

        age_consent = 1 if data.get("age_consent") else 0
        donation_consent = 1 if data.get("donation_consent") else 0
        last_don = (data.get("last_donation_date") or "").strip() or None

        db = get_db()
        cur = db.cursor()
        try:
            cur.execute("SELECT id FROM donors WHERE email = %s", (email,))
            if cur.fetchone():
                flash("This email is already registered.", "danger")
                return redirect(url_for("register"))

            # Phase 0: Aadhaar, health_condition, medications, and travel_history REMOVED.
            cur.execute(
                """
                INSERT INTO donors
                (full_name, occupation, email, phone, dob, blood_group,
                 permanent_address, gender, weight, whatsapp_number,
                 current_location, latitude, longitude, last_donation_date,
                 age_consent, donation_consent)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    (data.get("name") or "").strip(),
                    (data.get("occupation") or "").strip(),
                    email,
                    (data.get("phone") or "").strip(),
                    data.get("dob"),
                    (data.get("blood_group") or "").strip().upper(),
                    (data.get("permanent_address") or "").strip(),
                    (data.get("gender") or "").strip(),
                    _safe_float(data.get("weight")) or 0.0,
                    (data.get("whatsapp_number") or "").strip(),
                    (data.get("current_location") or "").strip(),
                    _safe_float(data.get("latitude")),
                    _safe_float(data.get("longitude")),
                    last_don,
                    age_consent,
                    donation_consent,
                ),
            )

            otp = generate_otp(6)
            expiry = datetime.now() + timedelta(minutes=10)
            cur.execute("DELETE FROM otp_verification WHERE email = %s", (email,))
            cur.execute(
                "INSERT INTO otp_verification (email, otp, expires_at) VALUES (%s,%s,%s)",
                (email, otp, expiry),
            )
            db.commit()
        finally:
            cur.close()
            db.close()

        sent = send_otp_email(email, otp)
        if not sent:
            flash("Failed to send OTP. Please try again.", "danger")
            return redirect(url_for("register"))

        session["verify_email"] = email
        flash(
            "OTP sent to demo outbox (open /outbox)." if config.DEMO_MODE else "OTP sent to your email.",
            "success",
        )
        return redirect(url_for("verify"))

    return redirect(url_for("home"))


@app.route("/verify")
def verify():
    return render_template("verify.html")


@app.route("/verify_otp", methods=["POST"])
def verify_otp():
    # Phase 0 FIX: indentation crash resolved!
    otp_entered = (request.form.get("otp") or "").strip()
    email = session.get("verify_email")
    if not email:
        flash("Session expired. Please register again.", "danger")
        return redirect(url_for("home"))

    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        cur.execute(
            "SELECT * FROM otp_verification WHERE email = %s AND otp = %s",
            (email, otp_entered),
        )
        record = cur.fetchone()
        if not record:
            flash("Invalid OTP.", "danger")
            return redirect(url_for("verify"))

        exp = parse_dt(record["expires_at"])
        if exp and datetime.now() > exp:
            flash("OTP expired. Please request a new OTP.", "warning")
            return redirect(url_for("verify"))

        raw_password = generate_password()
        hashed_password = generate_password_hash(raw_password)

        cur.execute(
            "UPDATE donors SET verified = 1, password_code = %s WHERE email = %s",
            (hashed_password, email),
        )
        cur.execute("DELETE FROM otp_verification WHERE email = %s", (email,))
        db.commit()
    finally:
        cur.close()
        db.close()

    email_sent = send_registration_success_email(email, raw_password)
    session.pop("verify_email", None)

    if email_sent:
        flash(
            "Verification complete! Credentials written to demo outbox (/outbox)."
            if config.DEMO_MODE
            else "Registration successful! Credentials sent to your email.",
            "success",
        )
    else:
        flash("Registration verified, but message delivery failed. Ask coordinator to reset your password.", "warning")

    return redirect(url_for("login"))


@app.route("/resend_otp")
def resend_otp():
    email = session.get("verify_email")
    if not email:
        flash("Session expired. Please register again.", "danger")
        return redirect(url_for("home"))

    otp = generate_otp(6)
    expiry = datetime.now() + timedelta(minutes=10)
    db = get_db()
    cur = db.cursor()
    try:
        cur.execute("DELETE FROM otp_verification WHERE email = %s", (email,))
        cur.execute(
            "INSERT INTO otp_verification (email, otp, expires_at) VALUES (%s,%s,%s)",
            (email, otp, expiry),
        )
        db.commit()
    finally:
        cur.close()
        db.close()

    send_otp_email(email, otp)
    flash("New OTP generated.", "info")
    return redirect(url_for("verify"))


# ===========================================================================
# Phase 2: AI Request Intake (English / Hindi / Hinglish + PII Stripping)
# ===========================================================================
@app.route("/intake/parse", methods=["POST"])
def intake_parse():
    data = request.get_json(silent=True) or {}
    raw_text = data.get("text") or request.form.get("text") or ""
    result = intake_mod.parse_request_message(raw_text)
    return jsonify(result)


# ===========================================================================
# Blood Request Submission & Signed Token Accept/Decline
# ===========================================================================
@app.route("/request_blood", methods=["POST"])
def request_blood():
    name = (request.form.get("requester_name") or "").strip()
    blood_group = (request.form.get("blood_group") or "").strip().upper()
    component = (request.form.get("component") or "WHOLE_BLOOD").strip().upper()
    units = max(1, min(20, _safe_int(request.form.get("units"), 1)))
    hospital = (request.form.get("hospital") or "").strip()
    location = (request.form.get("location") or hospital).strip()
    phone = (request.form.get("phone") or "").strip()
    email = (request.form.get("email") or "").strip().lower()
    message = (request.form.get("message") or "").strip()
    needed_by_raw = (request.form.get("needed_by") or "").strip()
    needed_by_dt = parse_dt(needed_by_raw) if needed_by_raw else None
    req_lat = _safe_float(request.form.get("latitude"))
    req_lng = _safe_float(request.form.get("longitude"))

    if blood_group not in config.VALID_BLOOD_GROUPS:
        flash("Please choose a valid blood group.", "danger")
        return redirect(url_for("home"))
    if component not in config.VALID_COMPONENTS:
        component = "WHOLE_BLOOD"

    ticket_id = "TKT-" + uuid.uuid4().hex[:8].upper()

    # Phase 1: Request starts as PENDING_VERIFICATION. NO alerts sent until coordinator verifies!
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO blood_requests
            (ticket_id, requester_name, blood_group, component, units, hospital, location,
             latitude, longitude, phone, email, message, needed_by, status, created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING_VERIFICATION',%s)
            """,
            (
                ticket_id,
                name,
                blood_group,
                component,
                units,
                hospital,
                location,
                req_lat,
                req_lng,
                phone,
                email,
                message,
                needed_by_dt,
                datetime.now(),
            ),
        )
        db.commit()
    finally:
        cursor.close()
        db.close()

    send_message(
        email,
        f"Request Received — {ticket_id}",
        (
            f"Your blood request ({blood_group}, {component}, {units} unit(s)) at "
            f"{hospital or location} has been received.\n"
            f"Ticket ID: {ticket_id}\n"
            "Status: PENDING_VERIFICATION — no donor alerts will be sent until the "
            "blood centre coordinator verifies this request."
        ),
        category="NOTIFICATION",
    )

    flash(
        f"Request submitted! Ticket ID: {ticket_id}. Awaiting coordinator verification before alerts are sent.",
        "success",
    )
    return redirect(url_for("home"))


def _handle_signed_alert_link(expected_response: str):
    token_str = request.args.get("token", "").strip()
    payload, err = consume_action_token(token_str, expected_purpose="ALERT_RESPONSE")
    if err:
        messages = {
            "missing_token": "Missing response token. Unsigned links are not accepted.",
            "expired_token": "This response link has expired.",
            "invalid_token": "Invalid or forged response link.",
            "already_used": "This response link has already been used.",
            "wrong_purpose": "This link is not valid for blood request responses.",
            "unknown_token": "Unknown or revoked response link.",
        }
        return (
            render_template(
                "action_result.html",
                ok=False,
                title="Link Rejected",
                message=messages.get(err, "This response link is invalid."),
            ),
            400,
        )

    if (payload.get("response") or "").upper() != expected_response:
        return (
            render_template(
                "action_result.html",
                ok=False,
                title="Link Mismatch",
                message="Token action does not match this endpoint.",
            ),
            400,
        )

    matching_mod.handle_alert_response(payload, expected_response=expected_response)
    if expected_response == "YES":
        msg = "Thank you for agreeing to donate! The requester has been notified. Final screening happens at the blood centre."
    else:
        msg = "You have declined this request. The system is automatically alerting the next eligible donor."
    return render_template(
        "action_result.html",
        ok=True,
        title="Response Recorded",
        message=msg,
    )


@app.route("/accept_request")
def accept_request():
    return _handle_signed_alert_link("YES")


@app.route("/decline_request")
def decline_request():
    return _handle_signed_alert_link("NO")


# ===========================================================================
# Demo Outbox Viewer (Phase 1+ safe demo inspection)
# ===========================================================================
@app.route("/outbox")
def outbox_view():
    if not config.DEMO_MODE and not session.get("admin"):
        return redirect(url_for("admin_login"))
    category = request.args.get("category") or None
    messages = get_outbox_messages(limit=100, category=category)
    return render_template("outbox.html", messages=messages, active_category=category)


# ===========================================================================
# Feedback
# ===========================================================================
@app.route("/feedback")
def feedback():
    return render_template("feedback.html")


@app.route("/submit_feedback", methods=["POST"])
def submit_feedback():
    name = (request.form.get("name") or "").strip()
    email = (request.form.get("email") or "").strip()
    message = (request.form.get("message") or "").strip()
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute(
            "INSERT INTO feedback (name, email, message) VALUES (%s, %s, %s)",
            (name, email, message),
        )
        db.commit()
    finally:
        cursor.close()
        db.close()
    flash("Thank you for your feedback!", "success")
    return redirect(url_for("feedback"))


# ===========================================================================
# Authentication & Password Reset
# ===========================================================================
@app.route("/reset_password", methods=["GET", "POST"])
def reset_password():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        otp = generate_otp(6)
        otp_store[email] = {"otp": otp, "expires_at": datetime.now() + timedelta(minutes=10)}
        send_otp_email(email, otp)
        flash("OTP sent (check /outbox in demo mode).", "info")
        return render_template("verify_reset.html", email=email)
    return render_template("forgot_password.html")


@app.route("/verify_reset", methods=["POST"])
def verify_reset():
    email = (request.form.get("email") or "").strip().lower()
    otp = (request.form.get("otp") or "").strip()
    new_password = request.form.get("new_password") or ""
    confirm_password = request.form.get("confirm_password") or ""

    entry = otp_store.get(email)
    if not entry or entry["otp"] != otp or datetime.now() > entry["expires_at"]:
        flash("Invalid or expired OTP.", "danger")
        return render_template("verify_reset.html", email=email)

    if new_password != confirm_password:
        flash("Passwords do not match.", "danger")
        return render_template("verify_reset.html", email=email)

    if not re.match(r"^(?=.*[A-Z])(?=.*[a-z])(?=.*\d)(?=.*[@$!%*?&]).{8,}$", new_password):
        flash("Password must be 8+ chars with uppercase, lowercase, number, and special character.", "danger")
        return render_template("verify_reset.html", email=email)

    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute(
            "UPDATE donors SET password_code = %s WHERE email = %s",
            (generate_password_hash(new_password), email),
        )
        db.commit()
    finally:
        cursor.close()
        db.close()

    otp_store.pop(email, None)
    flash("Password reset successful! Please log in.", "success")
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""

        db = get_db()
        cursor = db.cursor()
        try:
            cursor.execute(
                "SELECT password_code FROM donors WHERE email = %s AND verified = 1",
                (email,),
            )
            row = cursor.fetchone()
        finally:
            cursor.close()
            db.close()

        if row and row[0] and check_password_hash(row[0], password):
            session["user_email"] = email
            return redirect(url_for("dashboard"))

        flash("Invalid credentials or account not yet verified.", "danger")
    return render_template("login.html")


@app.route("/change_password", methods=["GET", "POST"])
def change_password():
    if "user_email" not in session:
        flash("Please log in first.", "warning")
        return redirect(url_for("login"))

    email = session["user_email"]
    if request.method == "POST":
        old_password = request.form.get("old_password") or ""
        new_password = request.form.get("new_password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        db = get_db()
        cursor = db.cursor()
        try:
            cursor.execute("SELECT password_code FROM donors WHERE email = %s", (email,))
            row = cursor.fetchone()
            if not row or not row[0] or not check_password_hash(row[0], old_password):
                flash("Old password is incorrect.", "danger")
                return render_template("change_password.html")
            if new_password != confirm_password:
                flash("Passwords do not match.", "danger")
                return render_template("change_password.html")
            if not re.match(r"^(?=.*[A-Z])(?=.*[a-z])(?=.*\d)(?=.*[@$!%*?&]).{8,}$", new_password):
                flash("Password must be 8+ chars with uppercase, lowercase, number, and special character.", "danger")
                return render_template("change_password.html")

            cursor.execute(
                "UPDATE donors SET password_code = %s WHERE email = %s",
                (generate_password_hash(new_password), email),
            )
            db.commit()
        finally:
            cursor.close()
            db.close()

        session.pop("user_email", None)
        flash("Password changed successfully! Please log in again.", "success")
        return redirect(url_for("login"))

    return render_template("change_password.html")


@app.route("/logout")
def logout():
    session.pop("user_email", None)
    flash("You have been logged out successfully.", "info")
    return redirect(url_for("login"))


# ===========================================================================
# Admin / Coordinator Portal
# ===========================================================================
@app.route("/admin", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        if ADMIN_EMAIL and ADMIN_PASSWORD_HASH and email == ADMIN_EMAIL.lower() and check_password_hash(ADMIN_PASSWORD_HASH, password):
            session["admin"] = True
            session["admin_email"] = ADMIN_EMAIL
            return redirect(url_for("admin_dashboard"))
        flash("Invalid coordinator credentials.", "danger")
    return render_template("admin_login.html")


@app.route("/admin/feedback")
def admin_feedback():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT id, name, email, message, created_at FROM feedback ORDER BY created_at DESC")
        feedbacks = cursor.fetchall()
    finally:
        cursor.close()
        db.close()
    return render_template("admin_feedback.html", feedbacks=feedbacks)


@app.route("/admin/dashboard")
def admin_dashboard():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        # Phase 0: NO Aadhaar, health_condition, medications, or travel_history selected!
        cursor.execute(
            """
            SELECT
                id, full_name, occupation, dob, gender, blood_group, weight,
                permanent_address, current_location, email, phone, whatsapp_number,
                verified, available, deferred_until, last_donation_date, last_alerted_at,
                created_at, updated_at
            FROM donors
            ORDER BY id DESC
            """
        )
        donors = cursor.fetchall()

        cursor.execute("SELECT * FROM blood_requests ORDER BY created_at DESC")
        blood_requests = cursor.fetchall()

        cursor.execute("SELECT * FROM alerts ORDER BY sent_at DESC")
        all_alerts = cursor.fetchall()
        request_alerts: dict[int, list] = {}
        for al in all_alerts:
            request_alerts.setdefault(int(al["request_id"]), []).append(al)

        cursor.execute("SELECT id, name, email, message, created_at FROM feedback ORDER BY created_at DESC")
        feedbacks = cursor.fetchall()

        cursor.execute(
            """
            SELECT f.*, d.full_name FROM followups f
            JOIN donors d ON f.donor_id = d.id
            ORDER BY f.id DESC
            """
        )
        followups = cursor.fetchall()

        cursor.execute(
            """
            SELECT a.*, d.full_name, s.place, s.start_time, s.camp_code
            FROM appointments a
            JOIN donors d ON a.donor_id = d.id
            JOIN slots s ON a.slot_id = s.id
            ORDER BY s.start_time DESC
            """
        )
        appts = cursor.fetchall()

        cursor.execute("SELECT DISTINCT camp_code FROM slots WHERE camp_code IS NOT NULL AND is_active = 1")
        camp_codes = [r["camp_code"] for r in cursor.fetchall()]
    finally:
        cursor.close()
        db.close()

    flagged_count = sum(1 for f in followups if f.get("staff_flagged") and not f.get("flag_resolved"))
    return render_template(
        "admin_dashboard.html",
        donors=donors,
        blood_requests=blood_requests,
        request_alerts=request_alerts,
        feedbacks=feedbacks,
        followups=followups,
        flagged_count=flagged_count,
        appointments=appts,
        camp_codes=camp_codes,
    )


@app.route("/admin/requests/<int:req_id>/verify", methods=["POST"])
def admin_verify_request(req_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    res = matching_mod.verify_request(req_id, coordinator=session.get("admin_email", "coordinator"))
    if res.get("status") == "ESCALATED":
        flash(f"Request escalated to coordinator ({res.get('reason', 'no donors')}).", "warning")
    else:
        flash(
            f"Request verified! Wave {res.get('wave', 1)} sent {res.get('alerts_sent', 0)} alert(s) to Demo Outbox (/outbox).",
            "success",
        )
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/requests/<int:req_id>/advance_wave", methods=["POST"])
def admin_advance_wave(req_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    res = matching_mod.advance_request_wave(req_id, force_next=True)
    flash(f"Wave tick complete: status={res.get('status')}, alerts_sent={res.get('alerts_sent', 0)}.", "info")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/alerts/<int:alert_id>/donated", methods=["POST"])
def admin_mark_alert_donated(alert_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        cur.execute("SELECT donor_id FROM alerts WHERE id = %s", (alert_id,))
        row = cur.fetchone()
    finally:
        cur.close()
        db.close()
    if not row:
        flash("Alert not found.", "danger")
        return redirect(url_for("admin_dashboard"))

    res = followup_mod.mark_donated(donor_id=int(row["donor_id"]), alert_id=alert_id)
    flash(
        f"Marked DONATED. Bilingual aftercare sent to outbox; next eligible date: {res.get('next_eligible_date')}.",
        "success",
    )
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/appointments/<int:appt_id>/donated", methods=["POST"])
def admin_mark_appointment_donated(appt_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        cur.execute("SELECT donor_id FROM appointments WHERE id = %s", (appt_id,))
        row = cur.fetchone()
    finally:
        cur.close()
        db.close()
    if not row:
        flash("Appointment not found.", "danger")
        return redirect(url_for("admin_dashboard"))

    res = followup_mod.mark_donated(donor_id=int(row["donor_id"]), appointment_id=appt_id)
    flash(
        f"Marked DONATED. Bilingual aftercare sent to outbox; next eligible date: {res.get('next_eligible_date')}.",
        "success",
    )
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/followups/send_checkins", methods=["POST"])
def admin_send_checkins():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    force = request.form.get("force") == "1"
    sent = followup_mod.send_due_checkins(force=force)
    flash(f"Sent {len(sent)} next-day check-in message(s) to outbox.", "info")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/followups/send_reminders", methods=["POST"])
def admin_send_reminders():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    sent = followup_mod.send_due_eligibility_reminders()
    flash(f"Sent {len(sent)} eligibility reminder(s) to outbox.", "info")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/followups/<int:followup_id>/resolve", methods=["POST"])
def admin_resolve_followup(followup_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    db = get_db()
    cur = db.cursor()
    try:
        cur.execute("UPDATE followups SET flag_resolved = 1 WHERE id = %s", (followup_id,))
        db.commit()
    finally:
        cur.close()
        db.close()
    flash("Staff flag marked resolved.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/delete_feedback/<int:feedback_id>", methods=["POST"])
def admin_delete_feedback(feedback_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("DELETE FROM feedback WHERE id = %s", (feedback_id,))
        db.commit()
    finally:
        cursor.close()
        db.close()
    flash("Feedback deleted.", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/delete_request/<int:req_id>", methods=["POST"])
def admin_delete_request(req_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("DELETE FROM blood_requests WHERE id = %s", (req_id,))
        db.commit()
    finally:
        cursor.close()
        db.close()
    flash("Request deleted.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/logout")
def admin_logout():
    session.pop("admin", None)
    session.pop("admin_email", None)
    return redirect(url_for("admin_login"))


@app.route("/admin/verify/<int:donor_id>", methods=["POST"])
def admin_verify(donor_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("UPDATE donors SET verified = 1 WHERE id = %s", (donor_id,))
        db.commit()
    finally:
        cursor.close()
        db.close()
    flash("Donor verified.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/unverify/<int:donor_id>", methods=["POST"])
def admin_unverify(donor_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("UPDATE donors SET verified = 0 WHERE id = %s", (donor_id,))
        db.commit()
    finally:
        cursor.close()
        db.close()
    flash("Donor unverified.", "warning")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/reset_password/<int:donor_id>", methods=["POST"])
def admin_reset_password(donor_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    new_temp = generate_password()
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT email FROM donors WHERE id = %s", (donor_id,))
        donor = cursor.fetchone()
        if donor:
            cursor.execute(
                "UPDATE donors SET password_code = %s WHERE id = %s",
                (generate_password_hash(new_temp), donor_id),
            )
            db.commit()
            send_message(
                donor["email"],
                "Password Reset by Coordinator — RaktDhara",
                f"Your temporary password has been reset to: {new_temp}\nPlease log in and change it immediately.",
                category="ACCOUNT",
            )
    finally:
        cursor.close()
        db.close()
    flash("Password reset to a new random temporary password (sent to outbox in demo mode).", "info")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/delete/<int:donor_id>", methods=["POST"])
def admin_delete(donor_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    db = get_db()
    cursor = db.cursor()
    try:
        cursor.execute("DELETE FROM donors WHERE id = %s", (donor_id,))
        db.commit()
    finally:
        cursor.close()
        db.close()
    flash("Donor deleted.", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/slots/create", methods=["POST"])
def admin_create_slot():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    place = (request.form.get("place") or "").strip()
    start_time = (request.form.get("start_time") or "").strip()
    capacity = max(1, _safe_int(request.form.get("capacity"), 1))
    camp_code = (request.form.get("camp_code") or "").strip().upper() or None
    if not place or not start_time:
        flash("Place and start time are required.", "danger")
        return redirect(url_for("admin_dashboard"))
    appt_mod.create_slot(place=place, start_time=start_time.replace("T", " "), capacity=capacity, camp_code=camp_code)
    flash("Slot created.", "success")
    return redirect(url_for("admin_dashboard"))


# ===========================================================================
# Donor Dashboard & My Requests
# ===========================================================================
def get_dashboard_stats() -> dict:
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT COUNT(*) AS cnt FROM donors")
        total_donors = cursor.fetchone()["cnt"]
        cursor.execute("SELECT COUNT(*) AS cnt FROM blood_requests WHERE status IN ('PENDING_VERIFICATION','VERIFIED','MATCHING','OPEN')")
        open_tickets = cursor.fetchone()["cnt"]
        cursor.execute("SELECT COUNT(*) AS cnt FROM blood_requests WHERE status IN ('CLOSED','FULFILLED')")
        closed_tickets = cursor.fetchone()["cnt"]
        cursor.execute("SELECT COUNT(DISTINCT email) AS cnt FROM blood_requests")
        total_requestors = cursor.fetchone()["cnt"]
    finally:
        cursor.close()
        db.close()
    return {
        "total_donors": total_donors,
        "open_tickets": open_tickets,
        "closed_tickets": closed_tickets,
        "total_requestors": total_requestors,
    }


@app.route("/dashboard")
def dashboard():
    if "user_email" not in session:
        return redirect(url_for("login"))

    user_email = session["user_email"]
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT id, full_name, occupation, dob, gender, blood_group, weight,
                   permanent_address, current_location, email, phone, whatsapp_number,
                   verified, available, deferred_until, last_donation_date
            FROM donors WHERE email = %s
            """,
            (user_email,),
        )
        user = cursor.fetchone()
        if not user:
            session.pop("user_email", None)
            return redirect(url_for("login"))

        cursor.execute("SELECT * FROM blood_requests ORDER BY created_at DESC")
        blood_requests = cursor.fetchall()

        cursor.execute(
            "SELECT * FROM blood_requests WHERE email = %s ORDER BY created_at DESC",
            (user_email,),
        )
        my_requests = cursor.fetchall()

        # Phase 0 FIX: Star Donors query NOW includes `donation_count`!
        cursor.execute(
            """
            SELECT s.full_name, s.blood_group, s.email,
                   COUNT(*) AS donation_count
            FROM donor_responses dr
            JOIN blood_requests br ON dr.request_id = br.id
            LEFT JOIN donors s ON dr.donor_email = s.email
            WHERE dr.response = 'YES' AND br.status IN ('CLOSED', 'FULFILLED')
            GROUP BY s.full_name, s.blood_group, s.email
            ORDER BY donation_count DESC
            LIMIT 5
            """
        )
        star_donors = cursor.fetchall()

        # User's own active alerts (so logged-in donors can respond via signed link)
        cursor.execute(
            """
            SELECT a.*, br.ticket_id, br.blood_group, br.component, br.hospital, br.location
            FROM alerts a
            JOIN blood_requests br ON a.request_id = br.id
            WHERE a.donor_id = %s
            ORDER BY a.sent_at DESC LIMIT 20
            """,
            (user["id"],),
        )
        my_alerts = cursor.fetchall()

        # User's own appointments
        cursor.execute(
            """
            SELECT a.*, s.place, s.start_time, s.camp_code
            FROM appointments a
            JOIN slots s ON a.slot_id = s.id
            WHERE a.donor_id = %s
            ORDER BY s.start_time DESC
            """,
            (user["id"],),
        )
        my_appointments = cursor.fetchall()
    finally:
        cursor.close()
        db.close()

    # Phase 0 FIX: Donor can donate TO `donate_to` groups (NOT `receive_from`!)
    compatible_recipient_groups = matching_mod.get_compatible_recipient_groups(user.get("blood_group"))
    stats = get_dashboard_stats()

    return render_template(
        "dashboard.html",
        user=user,
        blood_requests=blood_requests,
        my_requests=my_requests,
        my_alerts=my_alerts,
        my_appointments=my_appointments,
        compatible_groups=compatible_recipient_groups,
        star_donors=star_donors,
        **stats,
    )


@app.route("/my_requests")
def my_requests():
    if "user_email" not in session:
        return redirect(url_for("login"))

    email = session["user_email"]
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT * FROM blood_requests WHERE email = %s ORDER BY created_at DESC", (email,))
        reqs = cursor.fetchall()
        for r in reqs:
            cursor.execute(
                """
                SELECT s.full_name, s.phone, s.blood_group, dr.donor_email, dr.response, dr.responded_at
                FROM donor_responses dr
                LEFT JOIN donors s ON dr.donor_email = s.email
                WHERE dr.request_id = %s
                ORDER BY dr.responded_at DESC
                """,
                (r["id"],),
            )
            responses = cursor.fetchall()
            r["responses"] = responses
            r["summary"] = {
                "yes": sum(1 for x in responses if x["response"] == "YES"),
                "no": sum(1 for x in responses if x["response"] == "NO"),
            }
    finally:
        cursor.close()
        db.close()

    return render_template("my_requests.html", requests=reqs)


# ===========================================================================
# Phase 3: Appointments, Pre-Booking Self-Check & Camp QR Mode
# ===========================================================================
@app.route("/appointments", methods=["GET"])
def appointments_page():
    slots = appt_mod.list_slots()
    self_check_result = None
    return render_template(
        "appointments.html",
        slots=slots,
        self_check_result=self_check_result,
        camp_code=None,
        qr_svg=None,
    )


@app.route("/appointments/self-check", methods=["POST"])
def appointments_self_check():
    """Stateless self-check: NEVER stores age/weight/illness/donation answers."""
    age = _safe_int(request.form.get("age"), -1)
    weight = _safe_float(request.form.get("weight"))
    gender = request.form.get("gender")
    last_don = request.form.get("last_donation_date") or None
    recent_illness = request.form.get("recent_illness") in ("yes", "1", "true", "on")

    result = appt_mod.evaluate_self_check(
        age=age if age >= 0 else None,
        weight_kg=weight,
        gender=gender,
        last_donation_date=last_don,
        recent_illness=recent_illness,
    )
    camp_code = request.form.get("camp_code") or None
    slots = appt_mod.list_slots(camp_code=camp_code)
    qr_svg = appt_mod.generate_qr_svg(f"{config.BASE_URL}/camp/{camp_code}") if camp_code else None
    return render_template(
        "appointments.html",
        slots=slots,
        self_check_result=result,
        camp_code=camp_code,
        qr_svg=qr_svg,
    )


@app.route("/appointments/book", methods=["POST"])
def appointments_book():
    if "user_email" not in session:
        flash("Please log in as a donor to book an appointment.", "warning")
        return redirect(url_for("login"))

    slot_id = _safe_int(request.form.get("slot_id"), 0)
    request_id = _safe_int(request.form.get("request_id"), 0) or None

    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        cur.execute("SELECT id, email FROM donors WHERE email = %s", (session["user_email"],))
        donor = cur.fetchone()
    finally:
        cur.close()
        db.close()
    if not donor:
        flash("Donor account not found.", "danger")
        return redirect(url_for("login"))

    res = appt_mod.book_slot(int(donor["id"]), donor["email"], slot_id, request_id=request_id)
    if res["ok"]:
        flash(f"Appointment #{res['appointment_id']} booked!", "success")
    elif res["error"] == "slot_full":
        flash("Sorry, that slot is already full.", "danger")
    elif res["error"] == "double_booking":
        flash("You already have an active booking for that slot.", "warning")
    else:
        flash("Could not book that slot.", "danger")

    camp_code = request.form.get("camp_code") or None
    if camp_code:
        return redirect(url_for("camp_view", camp_code=camp_code))
    return redirect(url_for("appointments_page"))


@app.route("/appointments/<int:appt_id>/confirm", methods=["POST"])
def appointments_confirm(appt_id):
    if not session.get("admin") and "user_email" not in session:
        return redirect(url_for("login"))
    res = appt_mod.confirm_appointment(appt_id)
    flash("Appointment confirmed." if res["ok"] else f"Error: {res.get('error')}", "success" if res["ok"] else "danger")
    return redirect(url_for("admin_dashboard" if session.get("admin") else "dashboard"))


@app.route("/appointments/<int:appt_id>/remind", methods=["POST"])
def appointments_remind(appt_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    res = appt_mod.remind_appointment(appt_id)
    flash("Reminder sent to outbox." if res["ok"] else f"Error: {res.get('error')}", "info" if res["ok"] else "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/appointments/<int:appt_id>/cancel", methods=["POST"])
def appointments_cancel(appt_id):
    if not session.get("admin") and "user_email" not in session:
        return redirect(url_for("login"))
    res = appt_mod.cancel_appointment(appt_id)
    flash("Appointment cancelled." if res["ok"] else f"Error: {res.get('error')}", "warning" if res["ok"] else "danger")
    return redirect(url_for("admin_dashboard" if session.get("admin") else "dashboard"))


@app.route("/appointments/<int:appt_id>/no_show", methods=["POST"])
def appointments_no_show(appt_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    res = appt_mod.mark_no_show(appt_id)
    flash("Marked no-show." if res["ok"] else f"Error: {res.get('error')}", "warning" if res["ok"] else "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/appointments/<int:appt_id>/reschedule", methods=["POST"])
def appointments_reschedule(appt_id):
    if not session.get("admin") and "user_email" not in session:
        return redirect(url_for("login"))
    new_slot_id = _safe_int(request.form.get("new_slot_id"), 0)
    res = appt_mod.reschedule_appointment(appt_id, new_slot_id)
    flash("Appointment rescheduled." if res["ok"] else f"Error: {res.get('error')}", "success" if res["ok"] else "danger")
    return redirect(url_for("admin_dashboard" if session.get("admin") else "dashboard"))


@app.route("/camp/<camp_code>")
def camp_view(camp_code):
    code = camp_code.strip().upper()
    slots = appt_mod.list_slots(camp_code=code)
    camp_url = f"{config.BASE_URL}/camp/{code}"
    qr_svg = appt_mod.generate_qr_svg(camp_url)
    return render_template(
        "appointments.html",
        slots=slots,
        self_check_result=None,
        camp_code=code,
        camp_url=camp_url,
        qr_svg=qr_svg,
    )


# ===========================================================================
# Phase 4: Post-Donation Check-In (Signed Single-Use YES/NO Links)
# ===========================================================================
@app.route("/followup/checkin")
def followup_checkin():
    token_str = request.args.get("token", "").strip()
    payload, err = consume_action_token(token_str, expected_purpose="FOLLOWUP_CHECKIN")
    if err:
        return (
            render_template(
                "action_result.html",
                ok=False,
                title="Check-In Link Rejected",
                message=f"This check-in link could not be accepted ({err}). Contact {config.BLOOD_CENTRE_NAME} at {config.BLOOD_CENTRE_PHONE} if you need help.",
            ),
            400,
        )
    res = followup_mod.record_checkin_response(int(payload["followup_id"]), payload["response"])
    if not res["ok"]:
        return render_template("action_result.html", ok=False, title="Error", message="Follow-up record not found."), 404

    if res["response"] == "NO":
        # Strictly NO AI medical advice! Show blood centre contact number + staff flag notice.
        msg = (
            f"Thank you for letting us know. We have flagged blood centre staff to follow up with you.\n"
            f"Please contact {res['blood_centre_name']} directly at {res['blood_centre_phone']} "
            "(no automated medical advice is provided by this app)."
        )
    else:
        msg = "Glad to hear you are feeling well! Thank you again for donating blood."
    return render_template(
        "action_result.html",
        ok=True,
        title="Check-In Recorded",
        message=msg,
        contact_phone=res["blood_centre_phone"] if res["response"] == "NO" else None,
        staff_flagged=res["staff_flagged"],
    )


# ===========================================================================
# Public Donor Status & Ticket Closure
# ===========================================================================
@app.route("/donor_status", methods=["GET", "POST"])
def donor_status():
    request_data = None
    donors = []
    summary = {"yes": 0, "no": 0}
    error = None

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT COUNT(*) AS total FROM donors WHERE blood_group IS NOT NULL")
        total_donors = cursor.fetchone()["total"]
        cursor.execute("SELECT COUNT(*) AS total FROM blood_requests")
        total_requests = cursor.fetchone()["total"]
        cursor.execute("SELECT COUNT(*) AS total FROM blood_requests WHERE status IN ('CLOSED','FULFILLED')")
        successful_donations = cursor.fetchone()["total"]
        cursor.execute("SELECT COUNT(*) AS total FROM blood_requests WHERE status IN ('PENDING_VERIFICATION','VERIFIED','MATCHING','OPEN')")
        open_tickets = cursor.fetchone()["total"]
        cursor.execute("SELECT COUNT(*) AS total FROM donor_responses WHERE response = 'YES'")
        yes_responses = cursor.fetchone()["total"]
        cursor.execute("SELECT COUNT(*) AS total FROM donor_responses WHERE response = 'NO'")
        no_responses = cursor.fetchone()["total"]

        cursor.execute(
            """
            SELECT DISTINCT s.full_name AS name, s.blood_group, dr.donor_email
            FROM donor_responses dr
            JOIN blood_requests br ON dr.request_id = br.id
            LEFT JOIN donors s ON dr.donor_email = s.email
            WHERE dr.response = 'YES' AND br.status IN ('CLOSED', 'FULFILLED')
            """
        )
        star_donors = cursor.fetchall()

        if request.method == "POST":
            ticket_id = (request.form.get("ticket_id") or "").strip().upper()
            cursor.execute("SELECT * FROM blood_requests WHERE ticket_id = %s", (ticket_id,))
            request_data = cursor.fetchone()
            if request_data:
                cursor.execute(
                    """
                    SELECT s.full_name, s.blood_group, dr.response, dr.responded_at
                    FROM donor_responses dr
                    LEFT JOIN donors s ON dr.donor_email = s.email
                    WHERE dr.request_id = %s
                    """,
                    (request_data["id"],),
                )
                donors = cursor.fetchall()
                summary["yes"] = sum(1 for d in donors if d["response"] == "YES")
                summary["no"] = sum(1 for d in donors if d["response"] == "NO")
            else:
                error = "Invalid Ticket ID. Please try again."
    finally:
        cursor.close()
        db.close()

    return render_template(
        "donor_status.html",
        request_data=request_data,
        donors=donors,
        star_donors=star_donors,
        summary=summary,
        error=error,
        total_donors=total_donors,
        total_requests=total_requests,
        successful_donations=successful_donations,
        open_tickets=open_tickets,
        closed_tickets=successful_donations,
        yes_responses=yes_responses,
        no_responses=no_responses,
    )


@app.route("/close_ticket/<int:ticket_id>", methods=["POST"])
def close_ticket(ticket_id):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute("SELECT * FROM blood_requests WHERE id = %s", (ticket_id,))
        req = cursor.fetchone()
        if not req:
            flash("Invalid ticket ID.", "danger")
            return redirect(url_for("dashboard"))

        user_email = session.get("user_email")
        is_admin = bool(session.get("admin"))
        if not user_email and not is_admin:
            flash("Login required to close ticket.", "warning")
            return redirect(url_for("login"))

        authorized = is_admin or (user_email == req["email"])
        if not authorized and user_email:
            cursor.execute(
                "SELECT 1 FROM donor_responses WHERE request_id = %s AND donor_email = %s",
                (req["id"], user_email),
            )
            authorized = cursor.fetchone() is not None

        if authorized:
            cursor.execute(
                "UPDATE blood_requests SET status = 'CLOSED', closed_at = %s WHERE id = %s",
                (datetime.now(), ticket_id),
            )
            db.commit()
            flash("Ticket closed successfully.", "success")
        else:
            flash("You are not authorized to close this ticket.", "danger")
    finally:
        cursor.close()
        db.close()

    allowed_next = {"dashboard", "donor_status", "admin_dashboard", "my_requests"}
    next_page = request.args.get("next", "dashboard")
    return redirect(url_for(next_page if next_page in allowed_next else "dashboard"))


# ===========================================================================
# Background Scheduler (Waves, Follow-ups, Ticket Auto-Close)
# ===========================================================================
scheduler = BackgroundScheduler()


@scheduler.scheduled_job("interval", seconds=15)
def scheduled_wave_processor():
    try:
        matching_mod.process_all_active_waves()
    except Exception as exc:
        print(f"[SCHEDULER] wave processor error: {exc}")


@scheduler.scheduled_job("interval", hours=1)
def scheduled_followup_jobs():
    try:
        followup_mod.send_due_checkins()
        followup_mod.send_due_eligibility_reminders()
    except Exception as exc:
        print(f"[SCHEDULER] followup job error: {exc}")


if os.environ.get("DISABLE_SCHEDULER") != "1":
    try:
        scheduler.start()
    except Exception as exc:
        print(f"[SCHEDULER] start skipped: {exc}")


if __name__ == "__main__":
    # Phase 0: debug defaults to False (set FLASK_DEBUG=1 only if intentionally debugging locally)
    app.run(host="127.0.0.1", port=5000, debug=config.FLASK_DEBUG, use_reloader=False)
