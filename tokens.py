"""
Signed, expiring, single-use action tokens for donor responses and check-ins.

Uses itsdangerous.URLSafeTimedSerializer for cryptographic signing + expiry,
backed by the `action_tokens` DB table so every token can be consumed AT MOST ONCE.
"""

from datetime import datetime, timedelta
import json
import secrets
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

import config
from db import get_db, parse_dt


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(config.SECRET_KEY, salt="raktdhara-action-token-v1")


def create_action_token(
    purpose: str,
    payload: dict,
    max_age_seconds: int | None = None,
    db=None,
) -> str:
    """Create and persist a signed, expiring, single-use token."""
    ttl = max_age_seconds if max_age_seconds is not None else config.TOKEN_MAX_AGE_SECONDS
    jti = secrets.token_urlsafe(24)
    expires_at = datetime.now() + timedelta(seconds=ttl)

    data = {"jti": jti, "purpose": purpose, "payload": payload}
    token_str = _serializer().dumps(data)

    owns_db = db is None
    if owns_db:
        db = get_db()
    cur = db.cursor()
    try:
        cur.execute(
            """
            INSERT INTO action_tokens (jti, purpose, payload_json, expires_at)
            VALUES (%s, %s, %s, %s)
            """,
            (jti, purpose, json.dumps(payload), expires_at),
        )
        if owns_db:
            db.commit()
    finally:
        cur.close()
        if owns_db:
            db.close()
    return token_str


def consume_action_token(
    token_str: str,
    expected_purpose: str | None = None,
    max_age_seconds: int | None = None,
    db=None,
) -> tuple[dict | None, str | None]:
    """
    Validate and atomically consume a token.
    Returns (payload_dict, None) on success, or (None, error_reason) on failure.
    """
    if not token_str:
        return None, "missing_token"

    ttl = max_age_seconds if max_age_seconds is not None else config.TOKEN_MAX_AGE_SECONDS
    try:
        data = _serializer().loads(token_str, max_age=ttl)
    except SignatureExpired:
        return None, "expired_token"
    except BadSignature:
        return None, "invalid_token"

    jti = data.get("jti")
    purpose = data.get("purpose")
    if not jti or not purpose:
        return None, "malformed_token"
    if expected_purpose and purpose != expected_purpose:
        return None, "wrong_purpose"

    owns_db = db is None
    if owns_db:
        db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        if owns_db:
            db.begin_immediate()
        cur.execute(
            "SELECT id, purpose, payload_json, expires_at, used_at FROM action_tokens WHERE jti = %s",
            (jti,),
        )
        row = cur.fetchone()
        if not row:
            if owns_db:
                db.rollback()
            return None, "unknown_token"
        if row["used_at"] is not None:
            if owns_db:
                db.rollback()
            return None, "already_used"
        exp = parse_dt(row["expires_at"])
        if exp and datetime.now() > exp:
            if owns_db:
                db.rollback()
            return None, "expired_token"

        cur.execute(
            "UPDATE action_tokens SET used_at = %s WHERE jti = %s AND used_at IS NULL",
            (datetime.now(), jti),
        )
        if cur.rowcount != 1:
            if owns_db:
                db.rollback()
            return None, "already_used"

        if owns_db:
            db.commit()
        payload = json.loads(row["payload_json"])
        return payload, None
    except Exception:
        if owns_db:
            db.rollback()
        raise
    finally:
        cur.close()
        if owns_db:
            db.close()
