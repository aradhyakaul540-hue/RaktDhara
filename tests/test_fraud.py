"""Tests for Feature 3: Rule-based Fraud & Duplicate Detection."""

from datetime import datetime, timedelta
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
os.environ["FLASK_SECRET_KEY"] = "test-secret-key-for-fraud-123456"

import config
import db as db_mod
import fraud
import app as flask_app_mod


@pytest.fixture()
def fraud_env(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_fraud.db")
    monkeypatch.setattr(config, "SQLITE_PATH", test_db)
    monkeypatch.setattr(config, "DB_BACKEND", "sqlite")
    monkeypatch.setattr(config, "DEMO_MODE", True)
    db_mod._INITIALIZED_PATHS.clear()
    db_mod.init_sqlite_schema(test_db)
    flask_app_mod.app.config["TESTING"] = True
    return flask_app_mod.app.test_client()


def test_seeded_6_requests_flag_planted_repeats_only(fraud_env):
    count = fraud.seed_fake_requests()
    assert count == 6
    # Running again is idempotent and deletes nothing
    assert fraud.seed_fake_requests() == 0

    conn = db_mod.get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM blood_requests ORDER BY id ASC")
    reqs = cur.fetchall()
    cur.close()
    conn.close()

    assert len(reqs) == 6
    flags = fraud.evaluate_requests(reqs)
    by_ticket = {r["ticket_id"]: flags.get(r["id"], []) for r in reqs}

    # Normal requests must NOT be flagged
    assert by_ticket["TKT-FRD-NORM1"] == []
    assert by_ticket["TKT-FRD-NORM2"] == []

    # Planted duplicate pairs MUST be flagged
    assert any("duplicate" in msg.lower() for msg in by_ticket["TKT-FRD-BASEA"])
    assert any("duplicate" in msg.lower() for msg in by_ticket["TKT-FRD-REPTA"])
    assert any("duplicate" in msg.lower() for msg in by_ticket["TKT-FRD-BASEB"])
    assert any("duplicate" in msg.lower() for msg in by_ticket["TKT-FRD-REPTB"])

    # Admin dashboard renders the flags and keeps all 6 pending requests intact
    fraud_env.post("/admin", data={"email": "coordinator@test.invalid", "password": "TestAdmin@2026!"})
    resp = fraud_env.get("/admin/dashboard")
    assert resp.status_code == 200
    html = resp.data.decode("utf-8")
    assert "REVIEW FLAG" in html
    assert "Possible duplicate" in html
    for t in ("TKT-FRD-NORM1", "TKT-FRD-NORM2", "TKT-FRD-REPTA", "TKT-FRD-REPTB"):
        assert t in html


def test_rule_contact_rate_limit_3_in_24h():
    now = datetime(2026, 12, 25, 12, 0)
    sample = [
        {"id": 1, "ticket_id": "T1", "blood_group": "A+", "component": "PRBC", "hospital": "H1", "phone": "9000000001", "email": "a@x.invalid", "units": 1, "created_at": now - timedelta(hours=5)},
        {"id": 2, "ticket_id": "T2", "blood_group": "B+", "component": "PRBC", "hospital": "H2", "phone": "9000000001", "email": "b@x.invalid", "units": 1, "created_at": now - timedelta(hours=3)},
        {"id": 3, "ticket_id": "T3", "blood_group": "O+", "component": "WHOLE_BLOOD", "hospital": "H3", "phone": "9000000001", "email": "c@x.invalid", "units": 1, "created_at": now - timedelta(hours=1)},
        {"id": 4, "ticket_id": "T4", "blood_group": "AB+", "component": "WHOLE_BLOOD", "hospital": "H4", "phone": "9000000099", "email": "d@x.invalid", "units": 1, "created_at": now},
    ]
    flags = fraud.evaluate_requests(sample)
    assert any("High frequency" in m for m in flags[1])
    assert any("High frequency" in m for m in flags[2])
    assert any("High frequency" in m for m in flags[3])
    assert 4 not in flags


def test_rule_units_above_limit():
    now = datetime(2026, 12, 25, 12, 0)
    sample = [
        {"id": 10, "ticket_id": "U-OK", "blood_group": "A+", "component": "WHOLE_BLOOD", "hospital": "H1", "phone": "9111111111", "email": "u1@x.invalid", "units": config.FRAUD_LIMITS["max_units_before_flag"], "created_at": now},
        {"id": 11, "ticket_id": "U-HI", "blood_group": "B+", "component": "WHOLE_BLOOD", "hospital": "H2", "phone": "9222222222", "email": "u2@x.invalid", "units": config.FRAUD_LIMITS["max_units_before_flag"] + 2, "created_at": now},
    ]
    flags = fraud.evaluate_requests(sample)
    assert 10 not in flags
    assert any("High units requested" in m for m in flags[11])
