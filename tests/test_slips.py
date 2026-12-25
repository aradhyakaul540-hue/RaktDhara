"""Tests for Feature 5: Requisition Slip Reading."""

import glob
import io
import json
import os
import sys
from unittest.mock import MagicMock, patch
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ["DEMO_MODE"] = "1"
os.environ["DB_BACKEND"] = "sqlite"
os.environ["DISABLE_SCHEDULER"] = "1"
os.environ["FLASK_SECRET_KEY"] = "test-secret-key-for-slips-123456"

import config
import slip_reader
import app as flask_app_mod

SLIPS_DIR = os.path.join(ROOT, "demo_data", "slips")


def test_five_sample_slips_exist():
    files = sorted(glob.glob(os.path.join(SLIPS_DIR, "*.png")))
    assert len(files) == 5
    for f in files:
        assert os.path.getsize(f) > 500


def test_home_shows_sample_only_notice():
    flask_app_mod.app.config["TESTING"] = True
    client = flask_app_mod.app.test_client()
    r = client.get("/")
    assert r.status_code == 200
    assert b"Demo: upload sample slips only." in r.data


def test_rejects_invalid_extension_and_oversized_file():
    flask_app_mod.app.config["TESTING"] = True
    client = flask_app_mod.app.test_client()

    bad = client.post("/intake/slip", data={"slip": (io.BytesIO(b"hello"), "notes.txt")}, content_type="multipart/form-data")
    assert bad.get_json()["ok"] is False
    assert bad.get_json()["fallback"] is True

    # Fake PNG extension with non-PNG bytes
    spoof = client.post("/intake/slip", data={"slip": (io.BytesIO(b"not-a-png"), "fake.png")}, content_type="multipart/form-data")
    assert spoof.get_json()["ok"] is False

    # Oversized >5MB
    huge = client.post(
        "/intake/slip",
        data={"slip": (io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"0" * (slip_reader.MAX_UPLOAD_BYTES + 10)), "big.png")},
        content_type="multipart/form-data",
    )
    assert huge.get_json()["ok"] is False
    assert "5 MB" in huge.get_json()["error"]


def test_fallback_without_api_key_deletes_temp_file(monkeypatch):
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    flask_app_mod.app.config["TESTING"] = True
    client = flask_app_mod.app.test_client()

    sample_path = os.path.join(SLIPS_DIR, "slip_1_complete_opos.png")
    with open(sample_path, "rb") as fh:
        resp = client.post("/intake/slip", data={"slip": (io.BytesIO(fh.read()), "slip_1.png")}, content_type="multipart/form-data")
    data = resp.get_json()
    assert data["ok"] is False
    assert data["fallback"] is True
    assert data["temp_deleted"] is True


@pytest.mark.parametrize(
    "filename,mock_json,expected_missing",
    [
        ("slip_1_complete_opos.png", {"blood_group": "O+", "component": "WHOLE_BLOOD", "units": 2, "hospital": "Demo Government Hospital", "needed_by": "2026-12-26"}, []),
        ("slip_2_platelet_missing_date.png", {"blood_group": "A-", "component": "PLATELET", "units": 1, "hospital": "Demo District Hospital", "needed_by": None}, ["needed_by"]),
        ("slip_3_prbc_bneg.png", {"blood_group": "B-", "component": "PRBC", "units": 3, "hospital": "Demo Medical College", "needed_by": "2026-12-27"}, []),
        ("slip_4_blurry_missing_group.png", {"blood_group": "INVALID", "component": "PLASMA", "units": 2, "hospital": "Demo City Hospital", "needed_by": "2026-12-28"}, ["blood_group"]),
        ("slip_5_minimal_oneg.png", {"blood_group": "O-", "component": None, "units": None, "hospital": None, "needed_by": None}, ["component", "units", "hospital", "needed_by"]),
    ],
)
def test_5_samples_extract_validate_and_delete_temp(monkeypatch, filename, mock_json, expected_missing):
    monkeypatch.setattr(config, "LLM_API_KEY", "fake-test-key")
    monkeypatch.setattr(config, "LLM_MODEL", "gpt-4o-mini")

    fake_resp = MagicMock()
    fake_resp.raise_for_status.return_value = None
    fake_resp.json.return_value = {"choices": [{"message": {"content": json.dumps(mock_json)}}]}

    sample_path = os.path.join(SLIPS_DIR, filename)
    flask_app_mod.app.config["TESTING"] = True
    client = flask_app_mod.app.test_client()

    with patch("slip_reader.requests.post", return_value=fake_resp) as mock_post:
        with open(sample_path, "rb") as fh:
            resp = client.post("/intake/slip", data={"slip": (io.BytesIO(fh.read()), filename)}, content_type="multipart/form-data")

    assert mock_post.called
    assert mock_post.call_args.kwargs["json"]["model"] == "gpt-4o-mini"
    data = resp.get_json()
    assert data["ok"] is True
    assert data["temp_deleted"] is True
    assert data["extracted"]["missing_fields"] == expected_missing


def test_api_error_falls_back_cleanly_and_deletes_temp(monkeypatch):
    monkeypatch.setattr(config, "LLM_API_KEY", "fake-test-key")
    sample_path = os.path.join(SLIPS_DIR, "slip_1_complete_opos.png")
    flask_app_mod.app.config["TESTING"] = True
    client = flask_app_mod.app.test_client()

    with patch("slip_reader.requests.post", side_effect=RuntimeError("boom")):
        with open(sample_path, "rb") as fh:
            resp = client.post("/intake/slip", data={"slip": (io.BytesIO(fh.read()), "slip_1.png")}, content_type="multipart/form-data")
    data = resp.get_json()
    assert data["ok"] is False
    assert data["fallback"] is True
    assert data["temp_deleted"] is True
