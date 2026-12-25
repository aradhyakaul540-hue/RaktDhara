"""
Feature 4: Offline Donor Helpdesk (NO LLM, NO Conversation Storage).

Rules:
- Loads 20 bilingual FAQ entries from demo_data/faq.json (all `approved: false`,
  every answer marked PENDING BLOOD CENTRE APPROVAL).
- Matches strictly offline using `difflib.SequenceMatcher` + keyword overlap.
- For ANY symptom or personal eligibility question, ALWAYS responds with
  "please ask the blood centre" + contact phone number.
- Below match threshold, returns the blood centre phone number.
- Stores NO conversations anywhere (no DB table, no session, no logs).
"""

import difflib
import json
import os
import re

from flask import Blueprint, jsonify, render_template, request

import config

helpdesk_bp = Blueprint("helpdesk", __name__)

FAQ_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo_data", "faq.json")
MATCH_THRESHOLD = 0.42

# Trigger phrases for symptoms or personal medical eligibility — ALWAYS refer to blood centre!
_SAFETY_PATTERNS = re.compile(
    r"(?i)("
    r"fever|dizzy|dizziness|faint|fainting|pain|chest|bleeding|swelling|bruise|nausea|vomit|rash|weakness|sick|illness|cold|cough|infection|"
    r"eligible|eligibility|qualify|pregnant|pregnancy|breastfeed|period|diabetes|sugar|bp|blood\s*pressure|hypertension|thyroid|"
    r"medicine|medication|antibiotic|aspirin|insulin|tablet|vaccine|tattoo|piercing|surgery|malaria|dengue|jaundice|hepatitis|hiv|aids|hb|hemoglobin|haemoglobin|anemia|"
    r"can i donate if|am i allowed|should i donate|"
    r"बुखार|चक्कर|बेहोश|दर्द|सूजन|उल्टी|कमजोरी|बीमार|खांसी|संक्रमण|गर्भवती|दवाई|दवा|इंजेक्शन|टैटू|सर्जरी|डेंगू|मलेरिया|पीलिया|मधुमेह|हीमोग्लोबिन|पात्र|"
    r"bukhar|chakkar|dard|bimar|dawai|dawa|tablet|garbhvati|pregnant|eligible|patr"
    r")"
)

_TOKEN_RE = re.compile(r"[\w\u0900-\u097F]+", flags=re.UNICODE)


def load_faqs(path: str | None = None) -> list[dict]:
    with open(path or FAQ_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _tokenize(text: str) -> set[str]:
    stop = {
        "the", "a", "an", "is", "are", "i", "my", "me", "to", "of", "in", "on", "for", "and", "or",
        "can", "do", "does", "it", "be", "what", "how", "when", "why", "this", "that",
        "है", "हैं", "का", "की", "के", "को", "में", "से", "पर", "और", "क्या", "मैं",
        "hai", "hain", "ka", "ki", "ke", "ko", "mein", "me", "se", "aur", "kya",
    }
    return {t.lower() for t in _TOKEN_RE.findall(text or "") if len(t) > 1 and t.lower() not in stop}


def answer_question(question: str, faqs: list[dict] | None = None) -> dict:
    """
    Pure stateless offline matcher. Stores nothing.
    """
    q = (question or "").strip()
    phone = config.BLOOD_CENTRE_PHONE
    centre = config.BLOOD_CENTRE_NAME

    if not q:
        return {
            "matched": False,
            "kind": "empty",
            "faq_id": None,
            "score": 0.0,
            "answer_en": f"Please type a question, or contact {centre} at {phone}.",
            "answer_hi": f"कृपया अपना प्रश्न लिखें, या {centre} से {phone} पर संपर्क करें।",
            "phone": phone,
            "approval_status": config.APPROVAL_STATUS,
        }

    # Safety rule: symptoms or personal eligibility -> ALWAYS refer to blood centre!
    if _SAFETY_PATTERNS.search(q):
        return {
            "matched": False,
            "kind": "refer_blood_centre",
            "faq_id": None,
            "score": 0.0,
            "answer_en": (
                f"For questions about symptoms or personal eligibility, please ask the blood centre directly. "
                f"Call {centre} at {phone}. (This app never gives medical advice or decides fitness.) "
                f"[{config.APPROVAL_STATUS}]"
            ),
            "answer_hi": (
                f"लक्षणों या व्यक्तिगत पात्रता के लिए कृपया सीधे रक्त केंद्र से पूछें (please ask the blood centre)। "
                f"{centre} का संपर्क नंबर: {phone}। [रक्त केंद्र की स्वीकृति लंबित / {config.APPROVAL_STATUS}]"
            ),
            "phone": phone,
            "approval_status": config.APPROVAL_STATUS,
        }

    items = faqs if faqs is not None else load_faqs()
    q_lc = q.lower()
    q_tokens = _tokenize(q)

    best_item = None
    best_score = 0.0

    for item in items:
        seq_best = 0.0
        for variant in item.get("questions", []):
            ratio = difflib.SequenceMatcher(None, q_lc, variant.lower()).ratio()
            if ratio > seq_best:
                seq_best = ratio

        kw_set = {k.lower() for k in item.get("keywords", [])}
        # Also include tokens from question variants
        for v in item.get("questions", []):
            kw_set |= _tokenize(v)

        overlap = len(q_tokens & kw_set) / max(1, len(q_tokens)) if q_tokens else 0.0
        # Exact keyword bonus (capped)
        kw_hits = sum(1 for k in item.get("keywords", []) if k.lower() in q_lc)
        kw_bonus = min(0.35, 0.14 * kw_hits)

        combined = min(1.0, 0.55 * seq_best + 0.45 * overlap + kw_bonus)
        if combined > best_score:
            best_score = combined
            best_item = item

    if best_item and best_score >= MATCH_THRESHOLD:
        return {
            "matched": True,
            "kind": "faq",
            "faq_id": best_item["id"],
            "score": round(best_score, 3),
            "approved": bool(best_item.get("approved", False)),
            "answer_en": best_item["answer_en"],
            "answer_hi": best_item["answer_hi"],
            "phone": phone,
            "approval_status": config.APPROVAL_STATUS,
        }

    return {
        "matched": False,
        "kind": "fallback_phone",
        "faq_id": None,
        "score": round(best_score, 3),
        "answer_en": (
            f"I could not find an approved answer for that question. "
            f"Please contact {centre} at {phone}."
        ),
        "answer_hi": (
            f"इस प्रश्न का सटीक उत्तर उपलब्ध नहीं है। "
            f"कृपया {centre} से {phone} पर संपर्क करें।"
        ),
        "phone": phone,
        "approval_status": config.APPROVAL_STATUS,
    }


@helpdesk_bp.route("/helpdesk", methods=["GET", "POST"])
def helpdesk_page():
    """Stateless chat box UI. Stores NO conversations anywhere."""
    question = ""
    reply = None
    if request.method == "POST":
        question = (request.form.get("question") or "").strip()
        reply = answer_question(question)
    return render_template("helpdesk.html", question=question, reply=reply)


@helpdesk_bp.route("/helpdesk/ask", methods=["POST"])
def helpdesk_ask():
    data = request.get_json(silent=True) or {}
    q = (data.get("question") or request.form.get("question") or "").strip()
    return jsonify(answer_question(q))
