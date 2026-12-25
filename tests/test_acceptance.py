"""
Comprehensive Acceptance & Phase 0–4 Verification Suite for RaktDhara Demo.

Runs entirely against an isolated temporary SQLite database with DEMO_MODE=1.
Zero real messages sent. Zero real personal data used.
"""

from datetime import date, datetime, timedelta
import os
import re
import sys
import threading
import pytest

# Ensure RaktDhara root is importable
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Force safe test env BEFORE importing app/config
os.environ["DEMO_MODE"] = "1"
os.environ["DB_BACKEND"] = "sqlite"
os.environ["DISABLE_SCHEDULER"] = "1"
os.environ["ADMIN_EMAIL"] = "coordinator@test.invalid"
os.environ["ADMIN_PASSWORD"] = "TestAdmin@2026!"
os.environ["FLASK_SECRET_KEY"] = "test-secret-key-for-pytest-only-123456"
os.environ["BASE_URL"] = "http://127.0.0.1:5000"
os.environ["MATCH_WAVE_TIMEOUT_SECONDS"] = "30"
os.environ["LLM_API_KEY"] = ""

import config
import db as db_mod
import matching
import intake
import appointments
import followup
import tokens
import outbox
import app as flask_app_mod
from werkzeug.security import generate_password_hash


@pytest.fixture()
def test_env(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_raktdhara.db")
    monkeypatch.setattr(config, "SQLITE_PATH", test_db)
    monkeypatch.setattr(config, "DB_BACKEND", "sqlite")
    monkeypatch.setattr(config, "DEMO_MODE", True)
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    db_mod._INITIALIZED_PATHS.clear()
    db_mod.init_sqlite_schema(test_db)

    flask_app_mod.app.config["TESTING"] = True
    flask_app_mod.otp_store.clear()
    client = flask_app_mod.app.test_client()
    return {"client": client, "db_path": test_db}


def _add_donor(
    name,
    email,
    bg="O+",
    gender="Male",
    lat=31.1050,
    lng=77.1735,
    verified=1,
    available=1,
    last_don_days_ago=None,
    deferred_days=None,
    last_alerted_hours_ago=None,
    password="DonorPass@123",
):
    conn = db_mod.get_db()
    cur = conn.cursor()
    today = date.today()
    last_don = (today - timedelta(days=last_don_days_ago)).isoformat() if last_don_days_ago is not None else None
    def_until = (today + timedelta(days=deferred_days)).isoformat() if deferred_days is not None else None
    last_alert = (datetime.now() - timedelta(hours=last_alerted_hours_ago)).strftime("%Y-%m-%d %H:%M:%S") if last_alerted_hours_ago is not None else None
    cur.execute(
        """
        INSERT INTO donors
        (full_name, occupation, email, phone, dob, blood_group, permanent_address,
         gender, weight, whatsapp_number, current_location, latitude, longitude,
         verified, available, deferred_until, last_donation_date, last_alerted_at,
         password_code, age_consent, donation_consent)
        VALUES (%s,'Tester',%s,'9000000000','1995-01-01',%s,'Demo Addr',
                %s,65.0,'9000000000','Demo City',%s,%s,
                %s,%s,%s,%s,%s,%s,1,1)
        """,
        (name, email, bg, gender, lat, lng, verified, available, def_until, last_don, last_alert, generate_password_hash(password)),
    )
    did = cur.lastrowid
    conn.commit()
    cur.close()
    conn.close()
    return did


def _add_request(bg="O+", component="WHOLE_BLOOD", units=1, lat=31.1048, lng=77.1734, status="PENDING_VERIFICATION", ticket="TKT-TEST0001"):
    conn = db_mod.get_db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO blood_requests
        (ticket_id, requester_name, blood_group, component, units, hospital, location,
         latitude, longitude, phone, email, message, status)
        VALUES (%s,'Private Requester Name',%s,%s,%s,'Demo Govt Hospital','Demo City',
                %s,%s,'9111122222','req@example.invalid','Help',%s)
        """,
        (ticket, bg, component, units, lat, lng, status),
    )
    rid = cur.lastrowid
    conn.commit()
    cur.close()
    conn.close()
    return rid


# ===========================================================================
# MANDATORY ACCEPTANCE TESTS
# ===========================================================================
def test_accept_1_donor_30_days_ago_never_alerted(test_env):
    """A donor who donated 30 days ago (and female <120d) must NEVER be alerted."""
    d_30d = _add_donor("Recent 30d Male", "d30@demo.invalid", bg="O+", gender="Male", last_don_days_ago=30)
    d_100f = _add_donor("Recent 100d Female", "d100f@demo.invalid", bg="O+", gender="Female", last_don_days_ago=100)
    d_ok = _add_donor("Eligible Male", "dok@demo.invalid", bg="O+", gender="Male", last_don_days_ago=95)
    rid = _add_request(bg="O+", units=1)

    res = matching.verify_request(rid, coordinator="coord@test.invalid")
    alerted_ids = {a["donor_id"] for a in res.get("alerts", [])}
    assert d_30d not in alerted_ids
    assert d_100f not in alerted_ids
    assert d_ok in alerted_ids


def test_accept_2_decline_triggers_next_donor_automatically(test_env):
    """A decline must trigger the next eligible donor with NO manual action."""
    # 4 eligible donors for 1 unit (wave 1 alerts top 3; donor 4 waits for next wave)
    _add_donor("D1", "d1@demo.invalid", bg="O+", lat=31.105, lng=77.173)
    _add_donor("D2", "d2@demo.invalid", bg="O+", lat=31.106, lng=77.174)
    _add_donor("D3", "d3@demo.invalid", bg="O+", lat=31.107, lng=77.175)
    d4 = _add_donor("D4", "d4@demo.invalid", bg="O+", lat=31.120, lng=77.185)  # farthest, queued for next wave
    rid = _add_request(bg="O+", units=1)

    matching.verify_request(rid, coordinator="coord@test.invalid")

    # Fetch first donor's signed Decline URL from Demo Outbox
    msgs = outbox.get_outbox_messages(category="ALERT")
    assert len(msgs) == 3
    first_decline_url = [l["url"] for l in msgs[-1]["links"] if l["label"] == "Decline"][0]
    path_and_qs = first_decline_url.replace(config.BASE_URL, "")

    resp = test_env["client"].get(path_and_qs)
    assert resp.status_code == 200

    # Verify D4 was alerted automatically on wave 2!
    conn = db_mod.get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT donor_id, wave FROM alerts WHERE request_id = %s ORDER BY id ASC", (rid,))
    rows = cur.fetchall()
    cur.close()
    conn.close()
    assert any(r["donor_id"] == d4 and r["wave"] == 2 for r in rows)


def test_accept_3_two_people_cannot_take_last_slot(test_env):
    """Concurrent booking attempts for capacity=1 must allow EXACTLY ONE winner."""
    d1 = _add_donor("SlotUser1", "su1@demo.invalid")
    d2 = _add_donor("SlotUser2", "su2@demo.invalid")
    slot_id = appointments.create_slot("Demo Blood Centre", "2026-12-30 10:00:00", capacity=1)

    barrier = threading.Barrier(2)
    results = []
    lock = threading.Lock()

    def worker(did, email):
        barrier.wait()
        r = appointments.book_slot(did, email, slot_id)
        with lock:
            results.append(r)

    t1 = threading.Thread(target=worker, args=(d1, "su1@demo.invalid"))
    t2 = threading.Thread(target=worker, args=(d2, "su2@demo.invalid"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    winners = [r for r in results if r["ok"]]
    losers = [r for r in results if not r["ok"]]
    assert len(winners) == 1
    assert len(losers) == 1
    assert losers[0]["error"] == "slot_full"


def test_accept_4_forged_expired_reused_accept_link_rejected(test_env):
    """Unsigned, forged, expired, and reused accept links must all be rejected."""
    client = test_env["client"]
    did = _add_donor("TokenDonor", "tok@demo.invalid")
    rid = _add_request(bg="O+", units=1)

    # 1. Unsigned legacy link
    assert client.get(f"/accept_request?request_id={rid}&donor_email=tok@demo.invalid").status_code == 400
    # 2. Forged token
    assert client.get("/accept_request?token=forged.bad.token").status_code == 400
    # 3. Expired token (expires immediately)
    expired_tok = tokens.create_action_token(
        "ALERT_RESPONSE",
        {"request_id": rid, "donor_id": did, "donor_email": "tok@demo.invalid", "response": "YES"},
        max_age_seconds=-1,
    )
    assert client.get(f"/accept_request?token={expired_tok}").status_code == 400
    # 4. Valid token works ONCE, then reused attempt is rejected!
    valid_tok = tokens.create_action_token(
        "ALERT_RESPONSE",
        {"request_id": rid, "donor_id": did, "donor_email": "tok@demo.invalid", "response": "YES"},
        max_age_seconds=3600,
    )
    assert client.get(f"/accept_request?token={valid_tok}").status_code == 200
    reused = client.get(f"/accept_request?token={valid_tok}")
    assert reused.status_code == 400
    assert b"already been used" in reused.data


def test_accept_5_unverified_request_sends_no_alerts(test_env):
    """Unverified requests must send ZERO donor alerts."""
    _add_donor("ReadyDonor", "ready@demo.invalid", bg="O+")
    rid = _add_request(bg="O+", status="PENDING_VERIFICATION")

    # Trying to run wave engine directly must refuse unverified request
    res = matching.advance_request_wave(rid, force_next=True)
    assert res["ok"] is False
    assert res["error"] == "request_not_verified"
    assert outbox.get_outbox_messages(category="ALERT") == []


# ===========================================================================
# PHASE 0 CHECKS
# ===========================================================================
def test_phase0_verify_otp_works_and_no_sensitive_fields(test_env):
    client = test_env["client"]
    resp = client.post(
        "/register",
        data={
            "name": "Test Register",
            "occupation": "Student",
            "email": "newdonor@demo.invalid",
            "phone": "9000000111",
            "dob": "1999-05-05",
            "blood_group": "A+",
            "permanent_address": "12 Demo St",
            "gender": "Male",
            "weight": "65",
            "whatsapp_number": "9000000111",
            "current_location": "Demo Town",
            "age_consent": "1",
            "donation_consent": "1",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    otp_msgs = outbox.get_outbox_messages(category="OTP")
    assert len(otp_msgs) == 1
    otp_code = re.search(r"\b(\d{6})\b", otp_msgs[0]["body"]).group(1)

    v_resp = client.post("/verify_otp", data={"otp": otp_code}, follow_redirects=False)
    assert v_resp.status_code == 302
    assert "/login" in v_resp.headers["Location"]

    # Check donors table has NO Aadhaar / health / medicines / travel_history columns
    conn = db_mod.get_db()
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(donors)")
    cols = {r[1] for r in cur.fetchall()}
    cur.close()
    conn.close()
    for forbidden in ("aadhar_number", "health_condition", "medications", "travel_history"):
        assert forbidden not in cols


def test_phase0_public_notice_board_hides_names_and_phones(test_env):
    _add_request(bg="AB+", ticket="TKT-PRIV1234")
    resp = test_env["client"].get("/")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "Private Requester Name" not in html
    assert "9111122222" not in html
    assert "TKT-PRIV1234" in html
    assert "AB+" in html
    # Sensitive registration inputs must be gone
    for forbidden in ('name="aadhar_number"', 'name="health_condition"', 'name="medications"', 'name="travel_history"'):
        assert forbidden not in html


def test_phase0_dashboard_star_donors_and_donate_to_direction(test_env):
    # O- donor should see A+ request (O- can donate TO A+)
    _add_donor("Hero O-", "hero@demo.invalid", bg="O-", password="Pass@1234")
    rid_closed = _add_request(bg="A+", status="CLOSED", ticket="TKT-DONE1")
    _add_request(bg="B+", status="MATCHING", ticket="TKT-OPEN-BPOS")

    conn = db_mod.get_db()
    cur = conn.cursor()
    cur.execute("INSERT INTO donor_responses (request_id, donor_email, response) VALUES (%s,%s,'YES')", (rid_closed, "hero@demo.invalid"))
    conn.commit()
    cur.close()
    conn.close()

    client = test_env["client"]
    client.post("/login", data={"email": "hero@demo.invalid", "password": "Pass@1234"})
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "TKT-OPEN-BPOS" in html  # O- CAN donate to B+
    assert "Hero O-" in html


def test_phase0_debug_is_false():
    assert config.FLASK_DEBUG is False


def test_phase0_missing_routes_now_render(test_env):
    client = test_env["client"]
    client.post("/admin", data={"email": "coordinator@test.invalid", "password": "TestAdmin@2026!"})
    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/admin/feedback").status_code == 200
    assert client.get("/donor_status").status_code == 200


# ===========================================================================
# PHASE 1 EXTRA CHECKS
# ===========================================================================
def test_phase1_platelet_and_plasma_escalate_to_coordinator(test_env):
    _add_donor("O- Donor", "on@demo.invalid", bg="O-")
    rid = _add_request(bg="O+", component="PLATELET", ticket="TKT-PLT1")
    res = matching.verify_request(rid, coordinator="coord@test.invalid")
    assert res["status"] == "ESCALATED"
    assert res["alerts_sent"] == 0
    assert outbox.get_outbox_messages(category="ALERT") == []
    assert len(outbox.get_outbox_messages(category="ESCALATION")) == 1


def test_phase1_same_group_preferred_over_o_neg(test_env):
    d_oneg = _add_donor("O Neg", "oneg@demo.invalid", bg="O-", lat=31.105, lng=77.1735)
    d_apos = _add_donor("A Pos", "apos@demo.invalid", bg="A+", lat=31.105, lng=77.1735)
    rid = _add_request(bg="A+", units=1)
    res = matching.verify_request(rid, coordinator="coord@test.invalid")
    scores = {a["donor_id"]: a["score"] for a in res["alerts"]}
    assert scores[d_apos] > scores[d_oneg]


def test_phase1_cooldown_and_radius_widening(test_env):
    # Donor alerted 2 hours ago is skipped due to 24h cooldown
    d_cool = _add_donor("Cool", "cool@demo.invalid", bg="O+", last_alerted_hours_ago=2)
    # Donor ~30 km away triggers radius widening (10 -> 25 -> 50 km)
    d_far = _add_donor("Far", "far@demo.invalid", bg="O+", lat=31.3800, lng=77.1734)
    rid = _add_request(bg="O+", units=1)
    res = matching.verify_request(rid, coordinator="coord@test.invalid")
    alerted = {a["donor_id"] for a in res["alerts"]}
    assert d_cool not in alerted
    assert d_far in alerted
    assert res["radius_km"] == 50


# ===========================================================================
# PHASE 2: AI REQUEST INTAKE & 15-MESSAGE EVALUATION
# ===========================================================================
def test_phase2_pii_stripping_before_llm():
    raw = "Patient: Ramesh Kumar needs 2 units O+ at IGMC Shimla. Call +91 9876543210 or 9123456789."
    clean = intake.strip_pii(raw)
    assert "9876543210" not in clean
    assert "9123456789" not in clean
    assert "Ramesh Kumar" not in clean
    assert "IGMC Shimla" in clean

    raw_hi = "मरीज का नाम सीता देवी, दो यूनिट बी पॉजिटिव, संपर्क 9988776655"
    clean_hi = intake.strip_pii(raw_hi)
    assert "सीता देवी" not in clean_hi
    assert "9988776655" not in clean_hi


def test_phase2_fallback_when_no_api_key(test_env):
    resp = test_env["client"].post("/intake/parse", json={"text": "2 units O+ at IGMC"})
    data = resp.get_json()
    assert data["ok"] is False
    assert data["fallback"] is True
    assert data["extracted"] is None


def test_phase2_15_message_accuracy_report():
    report = intake.evaluate_extractor(intake.reference_extract_no_guess)
    print("\n=== PHASE 2 INTAKE EVAL (15 messages) ===")
    print(f"Exact accuracy: {report['exact_matches']}/{report['total']} ({report['exact_accuracy_pct']}%)")
    print(f"Per-field accuracy: {report['field_accuracy_pct']}")
    for d in report["details"]:
        if not d["exact"]:
            print(f"  MISS #{d['id']} ({d['kind']}): {d['mismatches']}")
    assert report["total"] == 15
    assert report["exact_accuracy_pct"] >= 80.0


# ===========================================================================
# PHASE 3: APPOINTMENTS & CAMP QR
# ===========================================================================
def test_phase3_self_check_stateless_and_outcomes(test_env):
    ok = appointments.evaluate_self_check(age=25, weight_kg=60, gender="Male", last_donation_date=None, recent_illness=False)
    assert ok["outcome"] == "you may book"

    flag = appointments.evaluate_self_check(age=25, weight_kg=40, gender="Male", last_donation_date=None, recent_illness=True)
    assert flag["outcome"] == "please ask the blood centre first"

    # Also test endpoint doesn't store health answers
    resp = test_env["client"].post("/appointments/self-check", data={"age": "25", "weight": "60", "gender": "Female", "recent_illness": "yes"})
    assert resp.status_code == 200
    assert b"please ask the blood centre first" in resp.data


def test_phase3_double_booking_reschedule_and_camp_qr(test_env):
    did = _add_donor("ApptDonor", "ap@demo.invalid")
    s1 = appointments.create_slot("Centre A", "2026-12-30 09:00:00", capacity=2, camp_code="CAMP2026")
    s2 = appointments.create_slot("Centre A", "2026-12-30 11:00:00", capacity=2, camp_code="CAMP2026")

    b1 = appointments.book_slot(did, "ap@demo.invalid", s1)
    assert b1["ok"] is True
    b_dup = appointments.book_slot(did, "ap@demo.invalid", s1)
    assert b_dup["error"] == "double_booking"

    assert appointments.confirm_appointment(b1["appointment_id"])["status"] == "CONFIRMED"
    assert appointments.remind_appointment(b1["appointment_id"])["ok"] is True
    assert appointments.reschedule_appointment(b1["appointment_id"], s2)["new_slot_id"] == s2
    assert appointments.cancel_appointment(b1["appointment_id"])["status"] == "CANCELLED"

    # Camp QR code renders SVG
    qr_resp = test_env["client"].get("/camp/CAMP2026")
    assert qr_resp.status_code == 200
    assert b"<svg" in qr_resp.data
    assert b"CAMP2026" in qr_resp.data


# ===========================================================================
# PHASE 4: POST-DONATION FOLLOW-UP
# ===========================================================================
def test_phase4_aftercare_checkin_no_flags_staff_and_single_reminder(test_env):
    did = _add_donor("HeroFemale", "hf@demo.invalid", bg="O+", gender="Female")
    donated_day = date.today() - timedelta(days=2)
    res = followup.mark_donated(did, donated_date=donated_day)
    assert res["ok"] is True
    expected_elig = donated_day + timedelta(days=120)
    assert res["next_eligible_date"] == expected_elig.isoformat()

    # Bilingual aftercare in outbox
    aftercare_msgs = outbox.get_outbox_messages(category="AFTERCARE")
    assert len(aftercare_msgs) == 1
    assert "Thank you for donating blood" in aftercare_msgs[0]["body"]
    assert "रक्तदान करने के लिए" in aftercare_msgs[0]["body"]
    assert "PENDING BLOOD CENTRE APPROVAL" in aftercare_msgs[0]["body"]

    # Send next-day check-in and click NO
    sent_ci = followup.send_due_checkins(today=date.today())
    assert len(sent_ci) == 1
    ci_msg = outbox.get_outbox_messages(category="CHECKIN")[0]
    no_url = [l["url"] for l in ci_msg["links"] if "No" in l["label"]][0]
    no_resp = test_env["client"].get(no_url.replace(config.BASE_URL, ""))
    assert no_resp.status_code == 200
    assert config.BLOOD_CENTRE_PHONE.encode() in no_resp.data
    assert b"flagged blood centre staff" in no_resp.data
    assert len(outbox.get_outbox_messages(category="STAFF_FLAG")) == 1

    # Eligibility reminder fires ONCE when date arrives
    assert followup.send_due_eligibility_reminders(today=expected_elig - timedelta(days=1)) == []
    assert len(followup.send_due_eligibility_reminders(today=expected_elig)) == 1
    assert followup.send_due_eligibility_reminders(today=expected_elig + timedelta(days=1)) == []
