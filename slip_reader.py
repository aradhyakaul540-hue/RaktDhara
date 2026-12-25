"""
Feature 5: Requisition Slip Reading Blueprint (JPG / PNG up to 5 MB).

Safety guarantees:
- Demo notice on UI: "Demo: upload sample slips only."
- Validates file extension (JPG/PNG), magic bytes, and 5 MB max size.
- Sends image to the vision-capable model configured by config.LLM_MODEL using
  existing LLM_API_URL / LLM_API_KEY / LLM_TIMEOUT_SECONDS settings.
- Uses the exact same JSON schema and `intake.validate_intake_json()` validator.
- Never guesses missing fields; fills the request form for human review (never auto-submits).
- ALWAYS deletes the temporary upload file after extraction (even on error).
- Falls back cleanly to the manual form when no API key is configured or on any API error.
"""

import base64
import json
import os
import tempfile

from flask import Blueprint, jsonify, request
import requests

import config
import intake

slip_bp = Blueprint("slip_reader", __name__)

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png"}

SLIP_SYSTEM_PROMPT = (
    "You read a hospital blood requisition slip image. "
    "Return ONLY a valid JSON object with keys: "
    "blood_group, component, units, hospital, needed_by, missing_fields. "
    "Allowed blood_group: A+, A-, B+, B-, AB+, AB-, O+, O-, or null. "
    "Allowed component: WHOLE_BLOOD, PRBC, PLATELET, PLASMA, or null. "
    "units: positive integer or null. "
    "hospital: string or null. "
    "needed_by: ISO date string YYYY-MM-DD (or YYYY-MM-DD HH:MM) or null. "
    "Do NOT return patient names or phone numbers. "
    "NEVER guess blank, blurry, or illegible fields — return null and include the key in missing_fields."
)


def _detect_mime(header: bytes) -> str | None:
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def extract_slip_file(file_storage) -> dict:
    """
    Validate upload, save to temp file, call configured LLM API, validate JSON,
    and ALWAYS delete the temp file in `finally`.
    """
    if not file_storage or not getattr(file_storage, "filename", ""):
        return {"ok": False, "fallback": True, "error": "Please select a JPG or PNG image.", "extracted": None, "temp_deleted": True}

    ext = os.path.splitext(file_storage.filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return {"ok": False, "fallback": True, "error": "Only JPG and PNG images are accepted.", "extracted": None, "temp_deleted": True}

    raw_bytes = file_storage.read(MAX_UPLOAD_BYTES + 1)
    if not raw_bytes:
        return {"ok": False, "fallback": True, "error": "Uploaded file is empty.", "extracted": None, "temp_deleted": True}
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        return {"ok": False, "fallback": True, "error": "File exceeds the 5 MB limit.", "extracted": None, "temp_deleted": True}

    mime = _detect_mime(raw_bytes[:16])
    if not mime:
        return {"ok": False, "fallback": True, "error": "File content is not a valid JPG or PNG image.", "extracted": None, "temp_deleted": True}

    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix="raktdhara_slip_", suffix=ext)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw_bytes)

        if not config.LLM_API_KEY:
            return {
                "ok": False,
                "fallback": True,
                "error": "No LLM API key configured — please fill the form manually below.",
                "extracted": None,
                "temp_path_used": tmp_path,
            }

        with open(tmp_path, "rb") as fh:
            b64_img = base64.b64encode(fh.read()).decode("ascii")
        data_url = f"data:{mime};base64,{b64_img}"

        resp = requests.post(
            config.LLM_API_URL,
            headers={
                "Authorization": f"Bearer {config.LLM_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": config.LLM_MODEL,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": SLIP_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Extract only legible blood request fields as JSON. Never guess missing fields."},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    },
                ],
            },
            timeout=config.LLM_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        validated = intake.validate_intake_json(parsed)
        return {
            "ok": True,
            "fallback": False,
            "error": None,
            "extracted": validated,
            "temp_path_used": tmp_path,
        }
    except Exception as exc:
        return {
            "ok": False,
            "fallback": True,
            "error": f"Slip reading unavailable ({type(exc).__name__}). Please fill the form manually.",
            "extracted": None,
            "temp_path_used": tmp_path,
        }
    finally:
        # ALWAYS delete uploaded temp file after extraction or error
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


@slip_bp.route("/intake/slip", methods=["POST"])
def upload_slip():
    res = extract_slip_file(request.files.get("slip"))
    temp_path = res.pop("temp_path_used", None)
    res["temp_deleted"] = (temp_path is None) or (not os.path.exists(temp_path))
    status = 200 if (res["ok"] or res["fallback"]) else 400
    return jsonify(res), status
