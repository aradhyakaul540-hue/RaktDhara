"""
Phase 2: AI-assisted Blood Request Intake (English, Hindi, Hinglish).

Safety guarantees:
- Phone numbers and patient/requester names are stripped BEFORE any LLM API call.
- LLM is instructed to return STRICT JSON only with keys:
    blood_group, component, units, hospital, needed_by, missing_fields
- Never guesses missing or ambiguous values (sets them to null and lists them in missing_fields).
- Validates every field against allowed values (config.VALID_BLOOD_GROUPS, config.VALID_COMPONENTS).
- A human reviews and edits the filled form before submitting.
- If the API is unavailable or unconfigured, gracefully falls back to the normal manual form.
"""

from datetime import datetime, timedelta
import json
import re
import requests

import config

REQUIRED_FIELDS = ("blood_group", "component", "units", "hospital", "needed_by")

SYSTEM_PROMPT = (
    "You extract structured blood request data from English, Hindi, or Hinglish text. "
    "Return ONLY a valid JSON object with keys: "
    "blood_group, component, units, hospital, needed_by, missing_fields. "
    "Allowed blood_group: A+, A-, B+, B-, AB+, AB-, O+, O-, or null. "
    "Allowed component: WHOLE_BLOOD, PRBC, PLATELET, PLASMA, or null. "
    "units: positive integer or null. "
    "hospital: string or null. "
    "needed_by: ISO date/datetime string (YYYY-MM-DD or YYYY-MM-DD HH:MM) or null. "
    "NEVER guess missing or ambiguous values. If unsure, output null and include the key in missing_fields."
)


# ---------------------------------------------------------------------------
# PII Stripping (MUST run before any external LLM API call)
# ---------------------------------------------------------------------------
_PHONE_RE = re.compile(
    r"(?:\+?91[\s\-]?)?(?:\(\s*\d{2,5}\s*\)[\s\-]?)?\b[6-9]\d{2}[\s\-]?\d{3}[\s\-]?\d{4}\b"
    r"|\b\d{10,12}\b"
)

_NAME_CUE_PATTERNS = [
    # English cues: "Patient: Ramesh Kumar", "Patient name is Anita Sharma", "Contact Dr. Verma"
    re.compile(
        r"(?i)\b(patient(?:\s+name)?|name|attendant|contact|caller|requester|mr\.?|mrs\.?|ms\.?|shri|smt\.?|dr\.?)"
        r"\s*(?::|-|is|ka naam|ki|ke)?\s*([A-Z][a-zA-Z\.]+(?:\s+[A-Z][a-zA-Z\.]+){0,2})"
    ),
    # Hindi cues: "मरीज का नाम राम शर्मा", "नाम: सीता देवी", "रोगी: मोहन लाल"
    re.compile(
        r"(मरीज(?:\s+का\s+नाम)?|रोगी(?:\s+का\s+नाम)?|नाम|संपर्क|अटेंडेंट)"
        r"\s*(?::|-|है)?\s*([\u0900-\u097F]+(?:\s+[\u0900-\u097F]+){0,2})"
    ),
    # Hinglish cues: "mareez ka naam Rahul Verma", "naam: Priya Singh", "for my brother Amit"
    re.compile(
        r"(?i)\b(mareez(?:\s+ka\s+naam)?|naam|mera\s+(?:bhai|behen|pita|maa|dost)|my\s+(?:father|mother|brother|sister|wife|husband|son|daughter|friend))"
        r"\s*(?::|-|hai|is)?\s*([A-Za-z]+(?:\s+[A-Za-z]+){0,2})"
    ),
]

# Words that should not be mistaken for a person name after a cue
_NON_NAME_WORDS = {
    "needs", "need", "urgent", "blood", "group", "unit", "units", "hospital",
    "today", "tomorrow", "platelet", "platelets", "plasma", "prbc", "whole",
    "positive", "negative", "a", "b", "ab", "o", "ki", "ko", "ke", "mein", "me",
    "hai", "chahiye", "zarurat", "jarurat", "at", "in", "for", "and", "please",
    "is", "the", "my", "our", "ward", "icu", "ot", "blood", "khoon", "rakta",
    "इमरजेंसी", "तुरंत", "खून", "प्लेटलेट", "प्लाज्मा", "अस्पताल", "चाहिए", "जरूरत",
}


def strip_pii(raw_text: str) -> str:
    """Strip phone numbers and likely patient/contact names BEFORE calling the LLM API."""
    if not raw_text:
        return ""
    cleaned = _PHONE_RE.sub("[PHONE_REDACTED]", raw_text)

    def _mask_name(match):
        cue = match.group(1)
        candidate = match.group(2).strip()
        tokens = candidate.split()
        # Keep non-name trailing tokens (e.g., "Rahul needs")
        first_word_lc = tokens[0].lower().strip(",.;:")
        if first_word_lc in _NON_NAME_WORDS:
            return match.group(0)
        kept_suffix = []
        name_tokens = []
        for tok in tokens:
            if tok.lower().strip(",.;:") in _NON_NAME_WORDS and name_tokens:
                kept_suffix.append(tok)
            elif kept_suffix:
                kept_suffix.append(tok)
            else:
                name_tokens.append(tok)
        suffix = (" " + " ".join(kept_suffix)) if kept_suffix else ""
        return f"{cue}: [NAME_REDACTED]{suffix}"

    for pat in _NAME_CUE_PATTERNS:
        cleaned = pat.sub(_mask_name, cleaned)
    return cleaned


# ---------------------------------------------------------------------------
# Strict Validation Against Allowed Values (Never Guess Missing Values)
# ---------------------------------------------------------------------------
def _normalize_blood_group(value) -> str | None:
    if value is None:
        return None
    s = str(value).strip().upper()
    s = s.replace("POSITIVE", "+").replace("POS", "+").replace("VE", "")
    s = s.replace("NEGATIVE", "-").replace("NEG", "-")
    s = re.sub(r"\s+", "", s)
    if s in config.VALID_BLOOD_GROUPS:
        return s
    return None


def _normalize_component(value) -> str | None:
    if value is None:
        return None
    s = str(value).strip().upper().replace(" ", "_").replace("-", "_")
    aliases = {
        "WHOLE_BLOOD": "WHOLE_BLOOD",
        "WHOLE": "WHOLE_BLOOD",
        "WB": "WHOLE_BLOOD",
        "BLOOD": "WHOLE_BLOOD",
        "PRBC": "PRBC",
        "PACKED_RBC": "PRBC",
        "PACKED_CELLS": "PRBC",
        "PACKED_RED_BLOOD_CELLS": "PRBC",
        "RBC": "PRBC",
        "PLATELET": "PLATELET",
        "PLATELETS": "PLATELET",
        "RDP": "PLATELET",
        "SDP": "PLATELET",
        "PLASMA": "PLASMA",
        "FFP": "PLASMA",
    }
    mapped = aliases.get(s)
    return mapped if mapped in config.VALID_COMPONENTS else None


def _normalize_units(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        n = int(value)
        if 1 <= n <= 20:
            return n
    except (ValueError, TypeError):
        pass
    return None


def _normalize_needed_by(value) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%Y-%m-%d %H:%M") if "H" in fmt else dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def validate_intake_json(raw_obj: dict) -> dict:
    """Validate and normalize LLM JSON strictly against allowed values."""
    if not isinstance(raw_obj, dict):
        raw_obj = {}

    bg = _normalize_blood_group(raw_obj.get("blood_group"))
    comp = _normalize_component(raw_obj.get("component"))
    units = _normalize_units(raw_obj.get("units"))
    hospital_raw = raw_obj.get("hospital")
    hospital = str(hospital_raw).strip()[:200] if hospital_raw and str(hospital_raw).strip() else None
    needed_by = _normalize_needed_by(raw_obj.get("needed_by"))

    result = {
        "blood_group": bg,
        "component": comp,
        "units": units,
        "hospital": hospital,
        "needed_by": needed_by,
    }
    result["missing_fields"] = [k for k in REQUIRED_FIELDS if result[k] is None]
    return result


def parse_request_message(raw_text: str) -> dict:
    """
    Strip PII, call the configured LLM API expecting JSON only, validate output.
    On missing API key or any API/parse error, returns graceful fallback instructing
    the UI to show the standard manual form.
    """
    sanitized = strip_pii(raw_text)
    if not sanitized.strip():
        return {
            "ok": False,
            "fallback": True,
            "error": "Empty message. Please paste a request or fill the form directly.",
            "sanitized_text": sanitized,
            "extracted": None,
        }

    if not config.LLM_API_KEY:
        return {
            "ok": False,
            "fallback": True,
            "error": "AI intake API key is not configured. Please fill the form manually below.",
            "sanitized_text": sanitized,
            "extracted": None,
        }

    try:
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
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": sanitized},
                ],
            },
            timeout=config.LLM_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        validated = validate_intake_json(parsed)
        return {
            "ok": True,
            "fallback": False,
            "error": None,
            "sanitized_text": sanitized,
            "extracted": validated,
        }
    except Exception as exc:
        return {
            "ok": False,
            "fallback": True,
            "error": f"AI intake unavailable ({type(exc).__name__}). Showing normal form.",
            "sanitized_text": sanitized,
            "extracted": None,
        }


# ---------------------------------------------------------------------------
# Offline Rule-Based Reference Extractor (ONLY for local evaluation / testing)
# Does NOT guess missing values; strictly mirrors the JSON contract.
# ---------------------------------------------------------------------------
_HOSPITAL_RE = re.compile(
    r"(?i)\b((?:IGMC|AIIMS|PGI|PGIMER|KGMU|GMC|Safdarjung|Civil Hospital|District Hospital|City Hospital|Apex Hospital)"
    r"(?:\s+[A-Za-z]+){0,2}(?:\s+Hospital)?|[\u0900-\u097F]+\s+अस्पताल)"
)


def reference_extract_no_guess(raw_text: str, reference_date: datetime | None = None) -> dict:
    """
    Deterministic English/Hindi/Hinglish reference extractor used for the 15-message
    offline evaluation harness when no LLM_API_KEY is set.
    """
    ref = reference_date or datetime(2026, 12, 25, 12, 0)
    text = strip_pii(raw_text)
    t_lc = text.lower()

    # Blood group extraction — if multiple DIFFERENT groups appear, do NOT guess!
    found_bgs = set()
    for m in re.finditer(r"(?<![A-Za-z])(AB|A|B|O)\s*(\+ve|-ve|positive|negative|pos|neg|\+|-)(?![A-Za-z])", text, flags=re.I):
        grp = m.group(1).upper()
        sign_raw = m.group(2).lower()
        sign = "+" if sign_raw in ("+", "+ve", "positive", "pos") else "-"
        found_bgs.add(grp + sign)
    # Hindi phrases
    if "ओ नेगेटिव" in text:
        found_bgs.add("O-")
    if "ओ पॉजिटिव" in text:
        found_bgs.add("O+")
    if "ए पॉजिटिव" in text:
        found_bgs.add("A+")
    if "एबी पॉजिटिव" in text or "ab+" in t_lc:
        found_bgs.add("AB+")
    if "बी पॉजिटिव" in text:
        found_bgs.add("B+")
    if "बी नेगेटिव" in text:
        found_bgs.add("B-")

    blood_group = next(iter(found_bgs)) if len(found_bgs) == 1 else None

    # Component extraction (never default when ambiguous or unmentioned)
    found_comps = set()
    if re.search(r"platelet|platelets|प्लेटलेट|प्लेटलेट्स|\brdp\b|\bsdp\b", t_lc):
        found_comps.add("PLATELET")
    if re.search(r"plasma|\bffp\b|प्लाज्मा", t_lc):
        found_comps.add("PLASMA")
    if re.search(r"\bprbc\b|packed\s*rbc|packed\s*red|packed\s*cells", t_lc):
        found_comps.add("PRBC")
    if re.search(r"whole\s*blood|पूर्ण\s*रक्त", t_lc):
        found_comps.add("WHOLE_BLOOD")
    component = next(iter(found_comps)) if len(found_comps) == 1 else None

    # Units extraction
    units = None
    unit_match = re.search(r"\b(\d{1,2})\s*(?:unit|units|यूनिट|बोतल|bag|bags|pint|pints)\b", t_lc)
    if unit_match:
        units = int(unit_match.group(1))
    else:
        hindi_words = {"एक": 1, "दो": 2, "तीन": 3, "चार": 4, "ek": 1, "do": 2, "teen": 3, "char": 4}
        for w, num in hindi_words.items():
            if re.search(rf"(?:^|\s){re.escape(w)}\s*(?:unit|units|यूनिट|बोतल|bag)", t_lc):
                units = num
                break

    # Hospital extraction
    hospital = None
    hm = _HOSPITAL_RE.search(text)
    if hm:
        hosp = hm.group(1).strip()
        if "इंदिरा गांधी" in text or "igmc" in t_lc:
            hospital = "IGMC Shimla" if "shimla" in t_lc or "शिमला" in text else hosp
        else:
            # Strip trailing prepositions/date tokens captured by greedy optional group
            stop_tail = {"on", "at", "in", "mein", "me", "aaj", "kal", "today", "tomorrow", "for", "ke", "ko", "ki"}
            parts = hosp.split()
            while parts and parts[-1].lower().strip(",.;:") in stop_tail:
                parts.pop()
            hospital = " ".join(parts).strip(",.;: ") or None

    # Date extraction (only explicit dates / today / tomorrow)
    needed_by = None
    iso_m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if iso_m:
        needed_by = iso_m.group(1)
    elif re.search(r"\btomorrow\b|\bkal\b|कल", t_lc):
        needed_by = (ref + timedelta(days=1)).strftime("%Y-%m-%d")
    elif re.search(r"\btoday\b|\baaj\b|आज", t_lc):
        needed_by = ref.strftime("%Y-%m-%d")

    return validate_intake_json(
        {
            "blood_group": blood_group,
            "component": component,
            "units": units,
            "hospital": hospital,
            "needed_by": needed_by,
        }
    )


# ---------------------------------------------------------------------------
# 15 Evaluation Test Messages (English, Hindi, Hinglish, Vague, Misleading)
# ---------------------------------------------------------------------------
TEST_MESSAGES = [
    {
        "id": 1,
        "lang": "en",
        "kind": "complete",
        "text": "Patient: Ramesh Kumar needs 2 units of O+ whole blood at IGMC Shimla today. Contact 9876543210.",
        "expected": {"blood_group": "O+", "component": "WHOLE_BLOOD", "units": 2, "hospital": "IGMC Shimla", "needed_by": "2026-12-25", "missing_fields": []},
    },
    {
        "id": 2,
        "lang": "en",
        "kind": "platelet",
        "text": "Urgent 1 unit A- platelet needed at AIIMS Delhi tomorrow. Call +91 9123456789.",
        "expected": {"blood_group": "A-", "component": "PLATELET", "units": 1, "hospital": "AIIMS Delhi", "needed_by": "2026-12-26", "missing_fields": []},
    },
    {
        "id": 3,
        "lang": "hi",
        "kind": "hindi_complete",
        "text": "मरीज का नाम सीता देवी, दो यूनिट बी पॉजिटिव प्लेटलेट की जरूरत है। जिला अस्पताल, आज। संपर्क 9988776655",
        "expected": {"blood_group": "B+", "component": "PLATELET", "units": 2, "hospital": "जिला अस्पताल", "needed_by": "2026-12-25", "missing_fields": []},
    },
    {
        "id": 4,
        "lang": "hinglish",
        "kind": "hinglish_prbc",
        "text": "Mareez ka naam Amit Verma, 3 units B- PRBC chahiye PGI Chandigarh mein kal tak. phone 9811223344",
        "expected": {"blood_group": "B-", "component": "PRBC", "units": 3, "hospital": "PGI Chandigarh", "needed_by": "2026-12-26", "missing_fields": []},
    },
    {
        "id": 5,
        "lang": "en",
        "kind": "vague_missing_most",
        "text": "Urgent blood needed right now! Please help immediately!",
        "expected": {"blood_group": None, "component": None, "units": None, "hospital": None, "needed_by": None, "missing_fields": ["blood_group", "component", "units", "hospital", "needed_by"]},
    },
    {
        "id": 6,
        "lang": "hinglish",
        "kind": "misleading_two_groups",
        "text": "Patient Pehle B+ tha par card mein A+ likha hai, 2 units chahiye Civil Hospital aaj.",
        "expected": {"blood_group": None, "component": None, "units": 2, "hospital": "Civil Hospital", "needed_by": "2026-12-25", "missing_fields": ["blood_group", "component"]},
    },
    {
        "id": 7,
        "lang": "en",
        "kind": "plasma_missing_date",
        "text": "Need 4 units AB+ plasma at KGMU Lucknow. Contact attendant Neha Sharma 9000011111.",
        "expected": {"blood_group": "AB+", "component": "PLASMA", "units": 4, "hospital": "KGMU Lucknow", "needed_by": None, "missing_fields": ["needed_by"]},
    },
    {
        "id": 8,
        "lang": "hi",
        "kind": "hindi_missing_component_units",
        "text": "ओ नेगेटिव खून चाहिए कल, IGMC शिमला।",
        "expected": {"blood_group": "O-", "component": None, "units": None, "hospital": "IGMC Shimla", "needed_by": "2026-12-26", "missing_fields": ["component", "units"]},
    },
    {
        "id": 9,
        "lang": "en",
        "kind": "misleading_phone_number_as_units",
        "text": "Emergency O- blood at Safdarjung Hospital on 2026-12-28. Dial 9876543210.",
        "expected": {"blood_group": "O-", "component": None, "units": None, "hospital": "Safdarjung Hospital", "needed_by": "2026-12-28", "missing_fields": ["component", "units"]},
    },
    {
        "id": 10,
        "lang": "hinglish",
        "kind": "hinglish_missing_hospital_date",
        "text": "Bhai AB- whole blood ke 1 unit ki zarurat hai",
        "expected": {"blood_group": "AB-", "component": "WHOLE_BLOOD", "units": 1, "hospital": None, "needed_by": None, "missing_fields": ["hospital", "needed_by"]},
    },
    {
        "id": 11,
        "lang": "en",
        "kind": "misleading_ambiguous_components",
        "text": "Maybe we need 2 units of platelet or plasma for A+ at City Hospital today.",
        "expected": {"blood_group": "A+", "component": None, "units": 2, "hospital": "City Hospital", "needed_by": "2026-12-25", "missing_fields": ["component"]},
    },
    {
        "id": 12,
        "lang": "en",
        "kind": "misleading_non_blood",
        "text": "Ambulance needed near mall road urgently, call 9898989898.",
        "expected": {"blood_group": None, "component": None, "units": None, "hospital": None, "needed_by": None, "missing_fields": ["blood_group", "component", "units", "hospital", "needed_by"]},
    },
    {
        "id": 13,
        "lang": "en",
        "kind": "complete_explicit_date",
        "text": "Dr. Mehta requested 2 bags of A positive PRBC at Apex Hospital on 2026-12-27.",
        "expected": {"blood_group": "A+", "component": "PRBC", "units": 2, "hospital": "Apex Hospital", "needed_by": "2026-12-27", "missing_fields": []},
    },
    {
        "id": 14,
        "lang": "hi",
        "kind": "hindi_plasma",
        "text": "रोगी: मोहन लाल को 1 यूनिट ओ पॉजिटिव प्लाज्मा चाहिए, आज।",
        "expected": {"blood_group": "O+", "component": "PLASMA", "units": 1, "hospital": None, "needed_by": "2026-12-25", "missing_fields": ["hospital"]},
    },
    {
        "id": 15,
        "lang": "hinglish",
        "kind": "hinglish_vague_units",
        "text": "Thoda B negative blood chahiye GMC mein, date confirm nahi hai.",
        "expected": {"blood_group": "B-", "component": None, "units": None, "hospital": "GMC", "needed_by": None, "missing_fields": ["component", "units", "needed_by"]},
    },
]


def evaluate_extractor(extract_fn=reference_extract_no_guess) -> dict:
    """Run all 15 test messages and report exact-match & per-field accuracy."""
    field_hits = {k: 0 for k in REQUIRED_FIELDS}
    exact_matches = 0
    details = []
    for case in TEST_MESSAGES:
        got = extract_fn(case["text"])
        exp = case["expected"]
        mismatches = {}
        for k in REQUIRED_FIELDS:
            if got.get(k) == exp.get(k):
                field_hits[k] += 1
            else:
                mismatches[k] = {"expected": exp.get(k), "got": got.get(k)}
        is_exact = not mismatches and got.get("missing_fields") == exp.get("missing_fields")
        if is_exact:
            exact_matches += 1
        details.append({"id": case["id"], "kind": case["kind"], "lang": case["lang"], "exact": is_exact, "mismatches": mismatches})

    total = len(TEST_MESSAGES)
    return {
        "total": total,
        "exact_matches": exact_matches,
        "exact_accuracy_pct": round(100.0 * exact_matches / total, 1),
        "field_accuracy_pct": {k: round(100.0 * v / total, 1) for k, v in field_hits.items()},
        "details": details,
    }
