"""
Centralized configuration for RaktDhara (Demo Version).

All secrets and BASE_URL are loaded from environment variables (never hardcoded).
Medical/eligibility rules and aftercare text live here in one place and are marked
PENDING BLOOD CENTRE APPROVAL.
"""

import os
import secrets

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# Runtime & Security
# ---------------------------------------------------------------------------
DEMO_MODE = _env_bool("DEMO_MODE", True)
FLASK_DEBUG = _env_bool("FLASK_DEBUG", False)
BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:5000").rstrip("/")

# Ephemeral secret only if DEMO_MODE is active and env var not supplied
SECRET_KEY = os.environ.get("FLASK_SECRET_KEY") or (
    secrets.token_urlsafe(32) if DEMO_MODE else None
)
if not SECRET_KEY:
    raise RuntimeError("FLASK_SECRET_KEY environment variable is required when DEMO_MODE=0.")

TOKEN_MAX_AGE_SECONDS = int(os.environ.get("TOKEN_MAX_AGE_SECONDS", "86400"))  # 24h

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
DB_BACKEND = os.environ.get("DB_BACKEND", "").strip().lower()  # 'mysql', 'sqlite', or auto
SQLITE_PATH = os.environ.get(
    "SQLITE_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_raktdhara.db"),
)

MYSQL_CONFIG = {
    "host": os.environ.get("MYSQL_HOST", "localhost"),
    "user": os.environ.get("MYSQL_USER", "root"),
    "password": os.environ.get("MYSQL_PASSWORD", ""),
    "database": os.environ.get("MYSQL_DATABASE", "uit_bloodbank22"),
}

# ---------------------------------------------------------------------------
# Admin / Coordinator Credentials (never hardcoded in source)
# ---------------------------------------------------------------------------
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "coordinator@example.org" if DEMO_MODE else "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

# ---------------------------------------------------------------------------
# SMTP (only used when DEMO_MODE=0)
# ---------------------------------------------------------------------------
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
EMAIL_ADDRESS = os.environ.get("EMAIL_ADDRESS", "")
EMAIL_PASSWORD = os.environ.get("EMAIL_PASSWORD", "")

# ---------------------------------------------------------------------------
# Blood Groups, Components & Compatibility (Red Cells)
# ---------------------------------------------------------------------------
VALID_BLOOD_GROUPS = ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-")
VALID_COMPONENTS = ("WHOLE_BLOOD", "PRBC", "PLATELET", "PLASMA")
RED_CELL_COMPONENTS = ("WHOLE_BLOOD", "PRBC")

COMPATIBILITY = {
    "A+":  {"donate_to": ["A+", "AB+"],                                      "receive_from": ["A+", "A-", "O+", "O-"]},
    "A-":  {"donate_to": ["A+", "A-", "AB+", "AB-"],                         "receive_from": ["A-", "O-"]},
    "B+":  {"donate_to": ["B+", "AB+"],                                      "receive_from": ["B+", "B-", "O+", "O-"]},
    "B-":  {"donate_to": ["B+", "B-", "AB+", "AB-"],                         "receive_from": ["B-", "O-"]},
    "AB+": {"donate_to": ["AB+"],                                            "receive_from": ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]},
    "AB-": {"donate_to": ["AB+", "AB-"],                                     "receive_from": ["A-", "B-", "AB-", "O-"]},
    "O+":  {"donate_to": ["O+", "A+", "B+", "AB+"],                          "receive_from": ["O+", "O-"]},
    "O-":  {"donate_to": ["O-", "O+", "A-", "A+", "B-", "B+", "AB-", "AB+"], "receive_from": ["O-"]},
}

# ---------------------------------------------------------------------------
# Phase 1: Matching Rules & Starting Weights (Configurable)
# ---------------------------------------------------------------------------
MATCH_WEIGHTS = {
    "nearness": 0.50,
    "past_response": 0.25,
    "same_group": 0.15,
    "rest_since_last_alert": 0.10,
}

NEW_DONOR_PAST_RESPONSE = 0.5
MATCH_RADIUS_STEPS_KM = (10, 25, 50)
ALERTS_PER_UNIT_MULTIPLIER = 3
ALERT_COOLDOWN_HOURS = 24
MATCH_WAVE_TIMEOUT_SECONDS = int(
    os.environ.get("MATCH_WAVE_TIMEOUT_SECONDS", "30" if DEMO_MODE else "900")
)

# ---------------------------------------------------------------------------
# Feature 3: Fraud & Duplicate Detection Limits (Rules Only — Never Auto-Reject)
# ---------------------------------------------------------------------------
FRAUD_LIMITS = {
    "duplicate_window_hours": int(os.environ.get("FRAUD_DUPLICATE_WINDOW_HOURS", "24")),
    "rate_window_hours": int(os.environ.get("FRAUD_RATE_WINDOW_HOURS", "24")),
    "contact_rate_limit": int(os.environ.get("FRAUD_CONTACT_RATE_LIMIT", "3")),
    "max_units_before_flag": int(os.environ.get("FRAUD_MAX_UNITS_BEFORE_FLAG", "4")),
}

# ---------------------------------------------------------------------------
# Phase 2: LLM Request Intake Settings
# ---------------------------------------------------------------------------
LLM_API_URL = os.environ.get("LLM_API_URL", "https://api.openai.com/v1/chat/completions")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "gpt-4o-mini")
LLM_TIMEOUT_SECONDS = int(os.environ.get("LLM_TIMEOUT_SECONDS", "15"))

# ---------------------------------------------------------------------------
# Phase 3 & 4: Eligibility Limits & Aftercare Text
# STATUS: PENDING BLOOD CENTRE APPROVAL
# The app never decides medical fitness, never diagnoses, and never replaces
# blood centre screening.
# ---------------------------------------------------------------------------
APPROVAL_STATUS = "PENDING BLOOD CENTRE APPROVAL"

BLOOD_CENTRE_NAME = os.environ.get("BLOOD_CENTRE_NAME", "Demo Government Hospital Blood Centre")
BLOOD_CENTRE_PHONE = os.environ.get("BLOOD_CENTRE_PHONE", "+91-0000-000000")
BLOOD_CENTRE_HOURS = os.environ.get("BLOOD_CENTRE_HOURS", "24x7 Emergency Desk (Demo)")

ELIGIBILITY_LIMITS = {
    "approval_status": APPROVAL_STATUS,
    "min_age_years": 18,
    "max_age_years": 65,
    "min_weight_kg": 45.0,
    "whole_blood_interval_days": {
        "male": 90,
        "female": 120,
        "other": 120,  # conservative default when gender is not male/female
    },
    "recent_illness_deferral_note": (
        "If you have had fever, infection, antibiotics, or recent illness, "
        "please speak with the blood centre medical team before booking."
    ),
}

AFTERCARE_TEXT = {
    "approval_status": APPROVAL_STATUS,
    "en": (
        "Thank you for donating blood today! [PENDING BLOOD CENTRE APPROVAL]\n"
        "- Rest for 10-15 minutes and have the refreshments provided.\n"
        "- Drink plenty of water/fluids over the next 24 hours.\n"
        "- Keep the bandage on for a few hours and avoid heavy lifting today.\n"
        "- Avoid smoking and alcohol for the next 24 hours.\n"
        "- If you feel dizzy or unwell, sit or lie down immediately and contact "
        f"{BLOOD_CENTRE_NAME} at {BLOOD_CENTRE_PHONE}."
    ),
    "hi": (
        "आज रक्तदान करने के लिए आपका हार्दिक धन्यवाद! [रक्त केंद्र की स्वीकृति लंबित]\n"
        "- कृपया 10-15 मिनट आराम करें और दिया गया जलपान लें।\n"
        "- अगले 24 घंटों में पर्याप्त पानी और तरल पदार्थ पिएं।\n"
        "- कुछ घंटों तक पट्टी लगी रहने दें और आज भारी सामान न उठाएं।\n"
        "- अगले 24 घंटों तक धूम्रपान और शराब से बचें।\n"
        "- यदि चक्कर आएं या अस्वस्थ महसूस हो, तो तुरंत बैठ या लेट जाएं और "
        f"{BLOOD_CENTRE_NAME} से {BLOOD_CENTRE_PHONE} पर संपर्क करें।"
    ),
}

CHECKIN_MESSAGE = {
    "approval_status": APPROVAL_STATUS,
    "en": "Are you feeling all right after your recent blood donation?",
    "hi": "क्या आप अपने हाल के रक्तदान के बाद ठीक महसूस कर रहे हैं?",
}

ELIGIBILITY_REMINDER_TEXT = {
    "approval_status": APPROVAL_STATUS,
    "en": (
        "You may now be eligible to donate whole blood again (subject to blood centre screening). "
        "Thank you for continuing to support patients."
    ),
    "hi": (
        "अब आप फिर से रक्तदान के लिए पात्र हो सकते हैं (रक्त केंद्र की जांच के अधीन)। "
        "रोगियों की सहायता जारी रखने के लिए धन्यवाद।"
    ),
}
