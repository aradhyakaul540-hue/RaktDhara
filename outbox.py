"""
Demo-safe message delivery layer.

When DEMO_MODE=1 (the default), NO real emails/SMS are ever sent. Messages are written
to the on-screen `outbox` table so coordinators and reviewers can inspect alerts,
signed Accept/Decline links, OTPs, appointment reminders, and aftercare messages.
"""

from datetime import datetime
from email.mime.text import MIMEText
import json
import smtplib

import config
from db import get_db


def send_message(
    to_email: str,
    subject: str,
    body: str,
    category: str = "GENERAL",
    links: list[dict] | None = None,
    db=None,
) -> bool:
    """Record message to demo outbox (DEMO_MODE=1) or send via SMTP (DEMO_MODE=0)."""
    if config.DEMO_MODE:
        owns_db = db is None
        if owns_db:
            db = get_db()
        cur = db.cursor()
        try:
            cur.execute(
                """
                INSERT INTO outbox (recipient, subject, body, category, links_json, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    to_email,
                    subject,
                    body,
                    category,
                    json.dumps(links) if links else None,
                    datetime.now(),
                ),
            )
            if owns_db:
                db.commit()
            return True
        finally:
            cur.close()
            if owns_db:
                db.close()

    # Real SMTP path (only when DEMO_MODE=0)
    if not config.EMAIL_ADDRESS or not config.EMAIL_PASSWORD:
        print("SMTP ERROR: EMAIL_ADDRESS or EMAIL_PASSWORD not configured.")
        return False
    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = config.EMAIL_ADDRESS
    msg["To"] = to_email
    try:
        server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30)
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(config.EMAIL_ADDRESS, config.EMAIL_PASSWORD)
        server.sendmail(config.EMAIL_ADDRESS, to_email, msg.as_string())
        server.quit()
        return True
    except Exception as exc:
        print(f"EMAIL ERROR: {exc}")
        return False


def get_outbox_messages(limit: int = 100, category: str | None = None) -> list[dict]:
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        if category:
            cur.execute(
                "SELECT * FROM outbox WHERE category = %s ORDER BY id DESC LIMIT %s",
                (category, limit),
            )
        else:
            cur.execute("SELECT * FROM outbox ORDER BY id DESC LIMIT %s", (limit,))
        rows = cur.fetchall()
        for r in rows:
            r["links"] = json.loads(r["links_json"]) if r.get("links_json") else []
        return rows
    finally:
        cur.close()
        db.close()
