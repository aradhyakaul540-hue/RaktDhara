"""Tests for Feature 4: Offline Donor Helpdesk (NO LLM, NO Conversation Storage)."""

import os
import sys
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ["DEMO_MODE"] = "1"
os.environ["DB_BACKEND"] = "sqlite"
os.environ["DISABLE_SCHEDULER"] = "1"
os.environ["FLASK_SECRET_KEY"] = "test-secret-key-for-helpdesk-123456"

import config
import helpdesk
import app as flask_app_mod


def test_faq_file_has_20_unapproved_pending_entries():
    faqs = helpdesk.load_faqs()
    assert len(faqs) == 20
    for f in faqs:
        assert f["approved"] is False
        assert "PENDING BLOOD CENTRE APPROVAL" in f["answer_en"]
        assert "PENDING BLOOD CENTRE APPROVAL" in f["answer_hi"]


@pytest.mark.parametrize(
    "question,expected_id",
    [
        ("How long does blood donation take?", "faq_01"),
        ("रक्तदान में कितना समय लगता है?", "faq_01"),
        ("kitne din baad dubara blood donate kar sakte hain", "faq_02"),
        ("What should I eat before donating blood?", "faq_04"),
        ("रक्तदान के बाद क्या करना चाहिए?", "faq_05"),
        ("appointment kaise book kare", "faq_06"),
        ("ticket status kaise check kare", "faq_12"),
        ("प्लेटलेट या प्लाज्मा अनुरोध कैसे पूरे होते हैं?", "faq_13"),
        ("camp qr code kya hota hai", "faq_14"),
        ("password bhul gaya reset kaise kare", "faq_19"),
    ],
)
def test_10_questions_across_three_languages_match(question, expected_id):
    res = helpdesk.answer_question(question)
    assert res["matched"] is True, f"Failed to match: {question} -> {res}"
    assert res["faq_id"] == expected_id


@pytest.mark.parametrize(
    "unrelated",
    [
        "Who won the cricket world cup last year?",
        "Recommend a good pizza restaurant nearby",
        "How to install Linux on my laptop?",
        "What is the weather in Shimla tomorrow?",
        "Tell me a joke about robots",
    ],
)
def test_5_unrelated_questions_return_phone_number(unrelated):
    res = helpdesk.answer_question(unrelated)
    assert res["matched"] is False
    assert config.BLOOD_CENTRE_PHONE in res["answer_en"]
    assert config.BLOOD_CENTRE_PHONE in res["answer_hi"]


@pytest.mark.parametrize(
    "sensitive",
    [
        "I have a fever, can I donate blood?",
        "I am feeling dizzy after standing up",
        "Am I eligible if I take blood pressure medicine?",
        "मुझे बुखार है क्या मैं खून दे सकता हूँ?",
        "mera tattoo kal banwaya tha kya main eligible hoon",
    ],
)
def test_symptoms_and_eligibility_always_refer_to_blood_centre(sensitive):
    res = helpdesk.answer_question(sensitive)
    assert res["matched"] is False
    assert res["kind"] == "refer_blood_centre"
    assert "please ask the blood centre" in res["answer_en"].lower()
    assert config.BLOOD_CENTRE_PHONE in res["answer_en"]


def test_helpdesk_page_and_no_session_storage():
    flask_app_mod.app.config["TESTING"] = True
    client = flask_app_mod.app.test_client()
    r = client.get("/helpdesk")
    assert r.status_code == 200
    assert b"Donor Helpdesk" in r.data

    p = client.post("/helpdesk/ask", json={"question": "How long does blood donation take?"})
    assert p.status_code == 200
    assert p.get_json()["faq_id"] == "faq_01"

    with client.session_transaction() as sess:
        assert dict(sess) == {}
