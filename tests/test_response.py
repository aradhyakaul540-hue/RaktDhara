"""Tests for Feature 6: Donor Response Prediction (estimate from past alerts)."""

from datetime import datetime
import os
import sys
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ["DEMO_MODE"] = "1"
os.environ["DB_BACKEND"] = "sqlite"
os.environ["DISABLE_SCHEDULER"] = "1"
os.environ["ADMIN_EMAIL"] = "coordinator@test.invalid"
os.environ["ADMIN_PASSWORD"] = "TestAdmin@2026!"
os.environ["FLASK_SECRET_KEY"] = "test-secret-key-for-response-123456"

import config
import db as db_mod
import matching
import response_score
import app as flask_app_mod
from werkzeug.security import generate_password_hash


@pytest.fixture()
def resp_env(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_response.db")
    monkeypatch.setattr(config, "SQLITE_PATH", test_db)
    monkeypatch.setattr(config, "DB_BACKEND", "sqlite")
    monkeypatch.setattr(config, "DEMO_MODE", True)
    db_mod._INITIALIZED_PATHS.clear()
    db_mod.init_sqlite_schema(test_db)
    flask_app_mod.app.config["TESTING"] = True
    return flask_app_mod.app.test_client()


def _seed_donor(name, email, bg="O+", lat=31.105, lng=77.1735):
    conn = db_mod.get_db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO donors
        (full_name, occupation, email, phone, dob, blood_group, permanent_address,
         gender, weight, whatsapp_number, current_location, latitude, longitude,
         verified, available, password_code, age_consent, donation_consent)
        VALUES (%s,'Demo',%s,'9000000000','1995-01-01',%s,'Demo Addr',
                'Male',65.0,'9000000000','Demo City',%s,%s,
                1,1,%s,1,1)
        """,
        (name, email, bg, lat, lng, generate_password_hash("Pass@1234")),
    )
    did = cur.lastrowid
    conn.commit()
    cur.close()
    conn.close()
    return did


def _seed_request(ticket, bg="O+", status="VERIFIED"):
    conn = db_mod.get_db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO blood_requests
        (ticket_id, requester_name, blood_group, component, units, hospital, location,
         latitude, longitude, phone, email, status, verified_by)
        VALUES (%s,'Demo Req',%s,'WHOLE_BLOOD',1,'Demo Hosp','Demo City',
                31.1048,77.1734,'9000000099','req@example.invalid',%s,'coord@test.invalid')
        """,
        (ticket, bg, status),
    )
    rid = cur.lastrowid
    conn.commit()
    cur.close()
    conn.close()
    return rid


def _add_alert(req_id, donor_id, email, status, response=None, arrived_at=None, donated_at=None, sent_at="2026-10-01 10:00:00"):
    conn = db_mod.get_db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO alerts (request_id, donor_id, donor_email, wave, radius_km, score, sent_at, expires_at, response, arrived_at, donated_at, status)
        VALUES (%s,%s,%s,1,10,0.5,%s,%s,%s,%s,%s,%s)
        """,
        (req_id, donor_id, email, sent_at, sent_at, response, arrived_at, donated_at, status),
    )
    conn.commit()
    cur.close()
    conn.close()


def test_new_donor_scores_exact_half():
    est = response_score.calculate_estimate([])
    assert est["reply_chance"] == 0.5
    assert est["turn_up_chance"] == 0.5
    assert est["past_response"] == 0.5
    assert est["label"] == "estimate from past alerts"


def test_counts_each_alert_once_and_arrived_counts_as_accepted():
    rows = [
        {"status": "DONATED", "response": "YES", "arrived_at": "2026-10-01", "donated_at": "2026-10-01"},
        {"status": "ARRIVED", "response": "YES", "arrived_at": "2026-10-02", "donated_at": None},
        {"status": "ACCEPTED", "response": "YES", "arrived_at": None, "donated_at": None},
        {"status": "DECLINED", "response": "NO", "arrived_at": None, "donated_at": None},
        {"status": "EXPIRED", "response": None, "arrived_at": None, "donated_at": None},
        {"status": "SENT", "response": None, "arrived_at": None, "donated_at": None},  # ignored (pending)
    ]
    est = response_score.calculate_estimate(rows)
    assert est["accepted"] == 3  # DONATED + ARRIVED + ACCEPTED
    assert est["arrived_or_donated"] == 2
    assert est["declined"] == 1
    assert est["expired"] == 1
    assert est["total_outcomes"] == 5
    assert est["reply_chance"] == pytest.approx((3 + 1) / (3 + 1 + 1 + 2), rel=1e-3)
    assert est["turn_up_chance"] == pytest.approx((2 + 1) / (3 + 2), rel=1e-3)


def test_reliable_donor_ranks_above_new_and_unreliable_all_else_equal(resp_env):
    d_reliable = _seed_donor("Reliable", "rel@demo.invalid")
    d_new = _seed_donor("Newbie", "new@demo.invalid")
    d_unrel = _seed_donor("Unreliable", "unrel@demo.invalid")

    r_hist1 = _seed_request("TKT-HIST-1", status="CLOSED")
    r_hist2 = _seed_request("TKT-HIST-2", status="CLOSED")
    r_hist3 = _seed_request("TKT-HIST-3", status="CLOSED")
    r_live = _seed_request("TKT-LIVE-1", status="VERIFIED")

    # Reliable: 3 donated alerts
    for rh in (r_hist1, r_hist2, r_hist3):
        _add_alert(rh, d_reliable, "rel@demo.invalid", "DONATED", "YES", arrived_at="2026-10-01", donated_at="2026-10-01")
    # Unreliable: 2 declined + 1 expired
    _add_alert(r_hist1, d_unrel, "unrel@demo.invalid", "DECLINED", "NO")
    _add_alert(r_hist2, d_unrel, "unrel@demo.invalid", "DECLINED", "NO")
    _add_alert(r_hist3, d_unrel, "unrel@demo.invalid", "EXPIRED")

    conn = db_mod.get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM blood_requests WHERE id = %s", (r_live,))
    live_req = cur.fetchone()
    ranked = matching.find_ranked_candidates(live_req, radius_km=10, cur=cur, now=datetime(2026, 12, 25, 12, 0))
    cur.close()
    conn.close()

    order = [c["donor"]["id"] for c in ranked]
    assert order == [d_reliable, d_new, d_unrel]

    # Coordinator dashboard shows BOTH chances & "estimate from past alerts" label
    resp_env.post("/admin", data={"email": "coordinator@test.invalid", "password": "TestAdmin@2026!"})
    page = resp_env.get("/admin/dashboard")
    assert page.status_code == 200
    html = page.data.decode("utf-8")
    assert "estimate from past alerts" in html.lower()
    assert "Reply:" in html
    assert "Turn-up:" in html

    # Donor dashboard must NOT show response estimates
    resp_env.get("/admin/logout")
    resp_env.post("/login", data={"email": "new@demo.invalid", "password": "Pass@1234"})
    donor_page = resp_env.get("/dashboard")
    assert donor_page.status_code == 200
    assert "estimate from past alerts" not in donor_page.data.decode("utf-8").lower()
