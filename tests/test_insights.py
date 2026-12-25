"""Tests for Feature 1: Demand Forecasting & Insights Blueprint."""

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
os.environ["FLASK_SECRET_KEY"] = "test-secret-key-for-insights-123456"

import config
import db as db_mod
import seed_history
import app as flask_app_mod


@pytest.fixture()
def insights_env(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_insights.db")
    monkeypatch.setattr(config, "SQLITE_PATH", test_db)
    monkeypatch.setattr(config, "DB_BACKEND", "sqlite")
    monkeypatch.setattr(config, "DEMO_MODE", True)
    db_mod._INITIALIZED_PATHS.clear()
    db_mod.init_sqlite_schema(test_db)
    seed_history.seed_history()
    flask_app_mod.app.config["TESTING"] = True
    return flask_app_mod.app.test_client()


def test_insights_redirects_when_logged_out(insights_env):
    resp = insights_env.get("/admin/insights", follow_redirects=False)
    assert resp.status_code == 302
    assert "/admin" in resp.headers["Location"]

    api_resp = insights_env.get("/admin/insights/data", follow_redirects=False)
    assert api_resp.status_code == 302


def test_insights_loads_when_logged_in_with_chart_and_banner(insights_env):
    insights_env.post("/admin", data={"email": "coordinator@test.invalid", "password": "TestAdmin@2026!"})
    resp = insights_env.get("/admin/insights")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "SYNTHETIC DATA" in html
    assert "demandSupplyChart" in html
    assert "componentSelect" in html
    assert "WHOLE_BLOOD" in html
    assert "PRBC" in html


def test_insights_component_selector_and_json_data(insights_env):
    insights_env.post("/admin", data={"email": "coordinator@test.invalid", "password": "TestAdmin@2026!"})
    for comp in ("WHOLE_BLOOD", "PRBC", "PLATELET", "PLASMA"):
        r = insights_env.get(f"/admin/insights/data?component={comp}")
        assert r.status_code == 200
        payload = r.get_json()
        assert payload["component"] == comp
        assert payload["is_synthetic"] is True
        assert len(payload["rows"]) == 8
        assert all(row["weeks_used"] > 0 for row in payload["rows"])


def test_seed_history_is_idempotent(insights_env):
    # Re-run seed_history and verify row counts do not double
    seed_history.seed_history()
    conn = db_mod.get_db()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM demand_history")
    d_cnt = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM blood_stock")
    s_cnt = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM camp_history")
    c_cnt = cur.fetchone()[0]
    cur.close()
    conn.close()
    assert d_cnt == 768
    assert s_cnt == 32
    assert c_cnt == 30


# Feature 2: Camp Planning tests
def test_camp_suggestions_show_month_and_count(insights_env):
    insights_env.post("/admin", data={"email": "coordinator@test.invalid", "password": "TestAdmin@2026!"})
    resp = insights_env.get("/admin/insights")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "Camp Planning Suggestions" in html
    assert "Demo Engineering College" in html
    assert "January" in html
    assert "Create camp slot" in html


def test_create_camp_slot_generates_qr_and_blocks_duplicate_place_date(insights_env):
    # Logged-out POST redirects to /admin
    unauth = insights_env.post(
        "/admin/insights/create_camp_slot",
        data={"place": "Demo University Campus", "start_time": "2027-01-15T10:00", "capacity": "20"},
        follow_redirects=False,
    )
    assert unauth.status_code == 302
    assert "/admin" in unauth.headers["Location"]

    # Log in as coordinator
    insights_env.post("/admin", data={"email": "coordinator@test.invalid", "password": "TestAdmin@2026!"})

    # Create camp slot
    r1 = insights_env.post(
        "/admin/insights/create_camp_slot",
        data={"place": "Demo University Campus", "start_time": "2027-01-15T10:00", "capacity": "20"},
        follow_redirects=True,
    )
    assert r1.status_code == 200
    html1 = r1.data.decode("utf-8")
    assert "Camp slot created" in html1

    # Extract generated camp_code from DB and verify QR page loads
    conn = db_mod.get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT camp_code, capacity FROM slots WHERE place = %s", ("Demo University Campus",))
    slots = cur.fetchall()
    cur.close()
    conn.close()
    assert len(slots) == 1
    camp_code = slots[0]["camp_code"]
    assert camp_code
    assert slots[0]["capacity"] == 20

    qr_resp = insights_env.get(f"/camp/{camp_code}")
    assert qr_resp.status_code == 200
    assert b"<svg" in qr_resp.data
    assert camp_code.encode() in qr_resp.data

    # Duplicate same place + same date MUST be blocked
    r2 = insights_env.post(
        "/admin/insights/create_camp_slot",
        data={"place": "Demo University Campus", "start_time": "2027-01-15T14:30", "capacity": "15"},
        follow_redirects=True,
    )
    assert r2.status_code == 200
    assert "Blocked duplicate" in r2.data.decode("utf-8")

    # Still only 1 slot in DB
    conn = db_mod.get_db()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM slots WHERE place = %s", ("Demo University Campus",))
    assert cur.fetchone()[0] == 1
    cur.close()
    conn.close()
