"""
Phase 3: Appointments, Stateless Pre-Booking Self-Check & Camp QR Mode.

Guarantees:
- Pre-booking self-check NEVER stores health answers (returns only
  "you may book" or "please ask the blood centre first").
- Overbooking and double booking are strictly prevented inside an atomic transaction
  (`BEGIN IMMEDIATE` on SQLite, `SELECT ... FOR UPDATE` on MySQL).
- Full lifecycle: book, confirm, remind, reschedule, cancel, mark_no_show.
- Camp mode generates a real SVG QR code pointing to BASE_URL/camp/<camp_code>
  (uses `qrcode` library if installed, otherwise zero-dependency pure-Python SVG QR).
"""

from datetime import date, datetime
import io

import config
from db import for_update_clause, get_db, parse_date, parse_dt
from outbox import send_message


# ---------------------------------------------------------------------------
# Stateless Pre-Booking Self-Check (NEVER persists answers!)
# ---------------------------------------------------------------------------
def evaluate_self_check(
    age: int | None,
    weight_kg: float | None,
    gender: str | None,
    last_donation_date: str | date | None,
    recent_illness: bool,
    today: date | None = None,
) -> dict:
    """
    Returns strictly:
      {"outcome": "you may book" | "please ask the blood centre first", "notes": [...]}
    Does NOT write to DB, session, or logs. Never decides medical fitness.
    """
    today = today or date.today()
    limits = config.ELIGIBILITY_LIMITS
    notes = []

    if age is None or age < limits["min_age_years"] or age > limits["max_age_years"]:
        notes.append(f"Age check ({limits['min_age_years']}–{limits['max_age_years']} years guideline).")
    if weight_kg is None or weight_kg < limits["min_weight_kg"]:
        notes.append(f"Weight check (minimum {limits['min_weight_kg']} kg guideline).")
    if last_donation_date:
        d = parse_date(last_donation_date)
        if d:
            g = (gender or "").strip().lower()
            min_days = limits["whole_blood_interval_days"].get(
                g if g in ("male", "female") else "other", 120
            )
            if (today - d).days < min_days:
                notes.append(f"Last whole blood donation interval check ({min_days} days guideline).")
    if recent_illness:
        notes.append(limits["recent_illness_deferral_note"])

    if notes:
        return {
            "outcome": "please ask the blood centre first",
            "approval_status": config.APPROVAL_STATUS,
            "notes": notes,
        }
    return {
        "outcome": "you may book",
        "approval_status": config.APPROVAL_STATUS,
        "notes": ["Final screening is always performed in person at the blood centre."],
    }


# ---------------------------------------------------------------------------
# Slot Management
# ---------------------------------------------------------------------------
def create_slot(place: str, start_time: str | datetime, capacity: int, camp_code: str | None = None, end_time: str | datetime | None = None) -> int:
    db = get_db()
    cur = db.cursor()
    try:
        cur.execute(
            """
            INSERT INTO slots (place, start_time, end_time, capacity, camp_code, is_active)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (place, start_time, end_time, int(capacity), camp_code or None),
        )
        slot_id = cur.lastrowid
        db.commit()
        return int(slot_id)
    finally:
        cur.close()
        db.close()


def list_slots(camp_code: str | None = None) -> list[dict]:
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        if camp_code:
            cur.execute(
                "SELECT * FROM slots WHERE is_active = 1 AND camp_code = %s ORDER BY start_time ASC",
                (camp_code,),
            )
        else:
            cur.execute("SELECT * FROM slots WHERE is_active = 1 ORDER BY start_time ASC")
        slots = cur.fetchall()
        for s in slots:
            cur.execute(
                """
                SELECT COUNT(*) AS cnt FROM appointments
                WHERE slot_id = %s AND status IN ('BOOKED', 'CONFIRMED')
                """,
                (s["id"],),
            )
            s["booked_count"] = int(cur.fetchone()["cnt"])
            s["remaining"] = max(0, int(s["capacity"]) - s["booked_count"])
        return slots
    finally:
        cur.close()
        db.close()


# ---------------------------------------------------------------------------
# Atomic Booking, Reschedule & Lifecycle
# ---------------------------------------------------------------------------
def book_slot(donor_id: int, donor_email: str, slot_id: int, request_id: int | None = None) -> dict:
    """
    Atomically book a slot. Strictly prevents:
    - overbooking (active count >= capacity)
    - double booking (same donor already BOOKED/CONFIRMED for same slot)
    """
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        db.begin_immediate()
        lock_sql = for_update_clause(db)
        cur.execute(f"SELECT * FROM slots WHERE id = %s AND is_active = 1 {lock_sql}", (slot_id,))
        slot = cur.fetchone()
        if not slot:
            db.rollback()
            return {"ok": False, "error": "slot_not_found"}

        # Double-booking guard for same donor + same slot
        cur.execute(
            """
            SELECT id FROM appointments
            WHERE donor_id = %s AND slot_id = %s AND status IN ('BOOKED', 'CONFIRMED')
            """,
            (donor_id, slot_id),
        )
        if cur.fetchone():
            db.rollback()
            return {"ok": False, "error": "double_booking"}

        # Capacity guard inside the write lock
        cur.execute(
            """
            SELECT COUNT(*) AS cnt FROM appointments
            WHERE slot_id = %s AND status IN ('BOOKED', 'CONFIRMED')
            """,
            (slot_id,),
        )
        active_count = int(cur.fetchone()["cnt"])
        if active_count >= int(slot["capacity"]):
            db.rollback()
            return {"ok": False, "error": "slot_full"}

        cur.execute(
            """
            INSERT INTO appointments (donor_id, donor_email, slot_id, request_id, status)
            VALUES (%s, %s, %s, %s, 'BOOKED')
            """,
            (donor_id, donor_email, slot_id, request_id),
        )
        appt_id = int(cur.lastrowid)

        send_message(
            donor_email,
            f"Appointment Booked — {slot['place']}",
            (
                f"Your blood donation appointment (#{appt_id}) is booked.\n"
                f"Place: {slot['place']}\n"
                f"Time: {slot['start_time']}\n"
                "Final screening will be performed in person at the blood centre."
            ),
            category="APPOINTMENT",
            db=db,
        )
        db.commit()
        return {"ok": True, "appointment_id": appt_id, "status": "BOOKED"}
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()


def _transition_status(appointment_id: int, new_status: str, allowed_from: tuple[str, ...]) -> dict:
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        db.begin_immediate()
        cur.execute("SELECT * FROM appointments WHERE id = %s", (appointment_id,))
        appt = cur.fetchone()
        if not appt:
            db.rollback()
            return {"ok": False, "error": "appointment_not_found"}
        if appt["status"] not in allowed_from:
            db.rollback()
            return {"ok": False, "error": f"invalid_transition_{appt['status']}_to_{new_status}"}
        cur.execute(
            "UPDATE appointments SET status = %s, updated_at = NOW() WHERE id = %s",
            (new_status, appointment_id),
        )
        db.commit()
        return {"ok": True, "appointment_id": appointment_id, "status": new_status}
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()


def confirm_appointment(appointment_id: int) -> dict:
    return _transition_status(appointment_id, "CONFIRMED", ("BOOKED",))


def cancel_appointment(appointment_id: int) -> dict:
    return _transition_status(appointment_id, "CANCELLED", ("BOOKED", "CONFIRMED"))


def mark_no_show(appointment_id: int) -> dict:
    return _transition_status(appointment_id, "NO_SHOW", ("BOOKED", "CONFIRMED"))


def remind_appointment(appointment_id: int) -> dict:
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        cur.execute(
            """
            SELECT a.*, s.place, s.start_time FROM appointments a
            JOIN slots s ON a.slot_id = s.id
            WHERE a.id = %s
            """,
            (appointment_id,),
        )
        appt = cur.fetchone()
        if not appt:
            return {"ok": False, "error": "appointment_not_found"}
        if appt["status"] not in ("BOOKED", "CONFIRMED"):
            return {"ok": False, "error": "not_active"}

        send_message(
            appt["donor_email"],
            f"Reminder: Blood Donation Appointment — {appt['place']}",
            f"Reminder for your appointment (#{appt['id']}) at {appt['place']} on {appt['start_time']}.",
            category="REMINDER",
            db=db,
        )
        cur.execute("UPDATE appointments SET reminded_at = NOW() WHERE id = %s", (appointment_id,))
        db.commit()
        return {"ok": True, "appointment_id": appointment_id, "reminded": True}
    finally:
        cur.close()
        db.close()


def reschedule_appointment(appointment_id: int, new_slot_id: int) -> dict:
    """Atomically move an active appointment to a different slot."""
    db = get_db()
    cur = db.cursor(dictionary=True)
    try:
        db.begin_immediate()
        lock_sql = for_update_clause(db)
        cur.execute(f"SELECT * FROM appointments WHERE id = %s {lock_sql}", (appointment_id,))
        appt = cur.fetchone()
        if not appt:
            db.rollback()
            return {"ok": False, "error": "appointment_not_found"}
        if appt["status"] not in ("BOOKED", "CONFIRMED"):
            db.rollback()
            return {"ok": False, "error": "cannot_reschedule_inactive"}
        if int(appt["slot_id"]) == int(new_slot_id):
            db.rollback()
            return {"ok": False, "error": "same_slot"}

        cur.execute(f"SELECT * FROM slots WHERE id = %s AND is_active = 1 {lock_sql}", (new_slot_id,))
        new_slot = cur.fetchone()
        if not new_slot:
            db.rollback()
            return {"ok": False, "error": "slot_not_found"}

        cur.execute(
            """
            SELECT id FROM appointments
            WHERE donor_id = %s AND slot_id = %s AND status IN ('BOOKED', 'CONFIRMED')
            """,
            (appt["donor_id"], new_slot_id),
        )
        if cur.fetchone():
            db.rollback()
            return {"ok": False, "error": "double_booking"}

        cur.execute(
            """
            SELECT COUNT(*) AS cnt FROM appointments
            WHERE slot_id = %s AND status IN ('BOOKED', 'CONFIRMED')
            """,
            (new_slot_id,),
        )
        if int(cur.fetchone()["cnt"]) >= int(new_slot["capacity"]):
            db.rollback()
            return {"ok": False, "error": "slot_full"}

        cur.execute(
            "UPDATE appointments SET slot_id = %s, status = 'BOOKED', updated_at = NOW() WHERE id = %s",
            (new_slot_id, appointment_id),
        )
        send_message(
            appt["donor_email"],
            f"Appointment Rescheduled — {new_slot['place']}",
            f"Your appointment (#{appointment_id}) moved to {new_slot['place']} at {new_slot['start_time']}.",
            category="APPOINTMENT",
            db=db,
        )
        db.commit()
        return {"ok": True, "appointment_id": appointment_id, "new_slot_id": new_slot_id, "status": "BOOKED"}
    except Exception:
        db.rollback()
        raise
    finally:
        cur.close()
        db.close()


# ---------------------------------------------------------------------------
# Pure-Python SVG QR Code Generator (uses `qrcode` library when available)
# ---------------------------------------------------------------------------
def _gf_mul(x: int, y: int) -> int:
    r = 0
    while y:
        if y & 1:
            r ^= x
        y >>= 1
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    return r


def _rs_gen_poly(nsym: int) -> list[int]:
    g = [1]
    exp = 1
    for _ in range(nsym):
        g = [
            (_gf_mul(g[i], 1) if i < len(g) else 0) ^ (_gf_mul(g[i - 1], exp) if i > 0 else 0)
            for i in range(len(g) + 1)
        ]
        exp = _gf_mul(exp, 2)
    return g


def _rs_encode(data: list[int], nsym: int) -> list[int]:
    gen = _rs_gen_poly(nsym)
    res = data + [0] * nsym
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data):]


def _bch_format_bits(mask: int) -> int:
    # ECC Level L = 01
    data = (0b01 << 3) | mask
    d = data << 10
    gen = 0b10100110111
    for i in range(14, 9, -1):
        if d & (1 << i):
            d ^= gen << (i - 10)
    return ((data << 10) | d) ^ 0b101010000010010


def _pure_qr_matrix(text: str) -> list[list[bool]]:
    """Minimal spec-compliant QR Code (Versions 1-4, Byte mode, ECC Level L)."""
    raw = text.encode("utf-8")
    # (version, size, data_codewords, ec_codewords, alignment_centers)
    specs = [
        (1, 21, 19, 7, []),
        (2, 25, 34, 10, [18]),
        (3, 29, 55, 15, [22]),
        (4, 33, 80, 20, [26]),
    ]
    chosen = next((s for s in specs if len(raw) + 2 <= s[2]), None)
    if chosen is None:
        raw = raw[: specs[-1][2] - 2]
        chosen = specs[-1]

    ver, size, data_cw, ec_cw, align = chosen
    bits: list[int] = []

    def push(val: int, length: int):
        for i in range(length - 1, -1, -1):
            bits.append((val >> i) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(raw), 8)
    for b in raw:
        push(b, 8)
    push(0, min(4, data_cw * 8 - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    cw = [int("".join(str(x) for x in bits[i:i + 8]), 2) for i in range(0, len(bits), 8)]
    pads = [0xEC, 0x11]
    p_i = 0
    while len(cw) < data_cw:
        cw.append(pads[p_i % 2])
        p_i += 1
    full_cw = cw + _rs_encode(cw, ec_cw)
    stream = []
    for byte in full_cw:
        for i in range(7, -1, -1):
            stream.append((byte >> i) & 1)

    mat = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_fn(r, c, val):
        mat[r][c] = bool(val)
        reserved[r][c] = True

    def place_finder(r0, c0):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(r, c, in_outer and (on_border or in_core))

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    for ac in align:
        for dr in range(-2, 3):
            for dc in range(-2, 3):
                r, c = ac + dr, ac + dc
                set_fn(r, c, max(abs(dr), abs(dc)) != 1)

    for i in range(8, size - 8):
        set_fn(6, i, i % 2 == 0)
        set_fn(i, 6, i % 2 == 0)

    # Dark module & reserve format info cells
    set_fn(size - 8, 8, True)
    for i in range(9):
        if not reserved[8][i]:
            reserved[8][i] = True
        if not reserved[i][8]:
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Place data bits (mask 0: (r + c) % 2 == 0)
    idx = 0
    up = True
    c = size - 1
    while c > 0:
        if c == 6:
            c -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                cc = c + dc
                if not reserved[r][cc]:
                    bit = stream[idx] if idx < len(stream) else 0
                    idx += 1
                    mat[r][cc] = bool(bit ^ (1 if (r + cc) % 2 == 0 else 0))
        up = not up
        c -= 2

    # Format info bits (mask 0)
    fmt = _bch_format_bits(0)
    for i in range(15):
        bit = bool((fmt >> i) & 1)
        if i < 6:
            mat[i][8] = bit
        elif i < 8:
            mat[i + 1][8] = bit
        else:
            mat[size - 15 + i][8] = bit

        if i < 8:
            mat[8][size - 1 - i] = bit
        elif i < 9:
            mat[8][7] = bit
        else:
            mat[8][14 - i] = bit
    return mat


def generate_qr_svg(url: str, box_size: int = 8) -> str:
    """Return an inline SVG string for a scannable QR code pointing to `url`."""
    try:
        import qrcode  # type: ignore
        import qrcode.image.svg  # type: ignore
        img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        return buf.getvalue().decode("utf-8")
    except Exception:
        pass

    matrix = _pure_qr_matrix(url)
    n = len(matrix)
    quiet = 4
    total = (n + 2 * quiet) * box_size
    rects = []
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                x = (c + quiet) * box_size
                y = (r + quiet) * box_size
                rects.append(f'<rect x="{x}" y="{y}" width="{box_size}" height="{box_size}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="220" height="220" role="img" aria-label="Camp QR Code">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#111111">{"".join(rects)}</g></svg>'
    )
