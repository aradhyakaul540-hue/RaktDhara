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
    assert d_cnt == 384
    assert s_cnt == 32
    assert c_cnt == 15
