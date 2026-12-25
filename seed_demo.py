"""
Seed script with STRICTLY MADE-UP donor, request, alert-history, slot, camp,
appointment, follow-up, and feedback data for local showcase demos.
Never uses real people, real phone numbers, or real emails.
Safe to run multiple times (idempotent).
"""

from datetime import date, datetime, timedelta
from werkzeug.security import generate_password_hash

from db import get_backend, get_db, init_sqlite_schema


DEMO_DONORS = [
    # (name, occ, email, phone, dob, bg, address, gender, weight, wa, loc, lat, lng, verified, avail, last_don_days_ago, deferred_days)
    # --- Original 10 donors ---
    ("Demo Donor Asha (O-)",   "Teacher",      "asha.demo@example.invalid",   "9000000001", "1996-04-12", "O-",  "Sector 1 Demo Town",  "Female", 58.0, "9000000001", "Near Demo Hospital (2 km)",   31.1048, 77.1734, 1, 1, 150,  None),
    ("Demo Donor Vikram (O+)", "Student",      "vikram.demo@example.invalid", "9000000002", "2001-08-20", "O+",  "Sector 2 Demo Town",  "Male",   68.0, "9000000002", "Demo Mall Area (4 km)",       31.1200, 77.1850, 1, 1, 120,  None),
    ("Demo Donor Meera (A+)",  "Engineer",     "meera.demo@example.invalid",  "9000000003", "1994-02-15", "A+",  "Sector 3 Demo Town",  "Female", 55.0, "9000000003", "Demo East (3 km)",            31.1150, 77.1900, 1, 1, 200,  None),
    ("Demo Donor Kabir (A+)",  "Student",      "kabir.demo@example.invalid",  "9000000004", "2000-11-05", "A+",  "Sector 4 Demo Town",  "Male",   72.0, "9000000004", "Demo North (6 km)",           31.1450, 77.1700, 1, 1, 100,  None),
    ("Demo Donor Priya (O+)",  "Nurse",        "priya.demo@example.invalid",  "9000000005", "1995-07-01", "O+",  "Sector 5 Demo Town",  "Female", 54.0, "9000000005", "Demo South (18 km)",          31.2600, 77.2100, 1, 1, 180,  None),
    ("Demo Donor Rohan (B+)",  "Merchant",     "rohan.demo@example.invalid",  "9000000006", "1992-09-25", "B+",  "Sector 6 Demo Town",  "Male",   75.0, "9000000006", "Demo West (32 km)",           31.3800, 77.1200, 1, 1, 30,   None),  # Male 30d < 90d -> NEVER alerted!
    ("Demo Donor Sanya (A+)",  "Designer",     "sanya.demo@example.invalid",  "9000000007", "1998-01-19", "A+",  "Sector 7 Demo Town",  "Female", 52.0, "9000000007", "Demo Hill (8 km)",            31.1580, 77.2100, 1, 1, 100,  None),  # Female 100d < 120d -> NEVER alerted!
    ("Demo Donor Dev (A+)",    "Driver",       "dev.demo@example.invalid",    "9000000008", "1990-05-30", "A+",  "Sector 8 Demo Town",  "Male",   70.0, "9000000008", "Demo Valley (15 km)",         31.2300, 77.1600, 1, 1, 160,  None),
    ("Demo Donor Neha (AB+)",  "Teacher",      "neha.demo@example.invalid",   "9000000009", "1997-12-03", "AB+", "Sector 9 Demo Town",  "Female", 60.0, "9000000009", "Demo Park (12 km)",           31.2000, 77.1900, 1, 1, None, 14),    # Deferred -> NEVER alerted!
    ("Demo Donor Arjun (O-)",  "Analyst",      "arjun.demo@example.invalid",  "9000000010", "1993-03-11", "O-",  "Sector 10 Demo Town", "Male",   74.0, "9000000010", "Demo Ridge (40 km)",          31.4500, 77.1700, 1, 1, 210,  None),
    # --- 10 additional varied donors across all 8 blood groups ---
    ("Demo Donor Ananya (A-)", "Architect",    "ananya.demo@example.invalid", "9000000011", "1995-09-14", "A-",  "Sector 11 Demo Town", "Female", 56.0, "9000000011", "Demo Market (5 km)",          31.1320, 77.1610, 1, 1, 195,  None),
    ("Demo Donor Karan (B-)",  "Technician",   "karan.demo@example.invalid",  "9000000012", "1991-06-22", "B-",  "Sector 12 Demo Town", "Male",   71.0, "9000000012", "Demo Bypass (7 km)",          31.1500, 77.1480, 1, 1, 140,  None),
    ("Demo Donor Kavya (AB-)", "Student",      "kavya.demo@example.invalid",  "9000000013", "2002-02-28", "AB-", "Sector 13 Demo Town", "Female", 53.0, "9000000013", "Demo Campus (9 km)",          31.1700, 77.1980, 1, 1, None, None),  # Brand-new (50/50)
    ("Demo Donor Rahul (B+)",  "Pharmacist",   "rahul.demo@example.invalid",  "9000000014", "1989-10-08", "B+",  "Sector 14 Demo Town", "Male",   78.0, "9000000014", "Demo Station (6 km)",         31.1380, 77.1950, 1, 1, 240,  None),
    ("Demo Donor Isha (AB+)",  "Accountant",   "isha.demo@example.invalid",   "9000000015", "1996-11-17", "AB+", "Sector 15 Demo Town", "Female", 59.0, "9000000015", "Demo Enclave (11 km)",        31.1900, 77.1550, 1, 1, 175,  None),
    ("Demo Donor Siddharth (A+)", "Professor", "sid.demo@example.invalid",    "9000000016", "1987-03-04", "A+",  "Sector 16 Demo Town", "Male",   69.0, "9000000016", "Demo Heights (21 km)",        31.2900, 77.1900, 1, 0, 180,  None),  # Unavailable -> skipped!
    ("Demo Donor Pooja (O+)",  "Librarian",    "pooja.demo@example.invalid",  "9000000017", "1994-08-09", "O+",  "Sector 17 Demo Town", "Female", 57.0, "9000000017", "Demo Garden (26 km)",         31.3300, 77.2100, 1, 1, 220,  None),
    ("Demo Donor Nikhil (B+)", "Engineer",     "nikhil.demo@example.invalid", "9000000018", "1999-04-27", "B+",  "Sector 18 Demo Town", "Male",   73.0, "9000000018", "Demo Crossing (37 km)",       31.4200, 77.1900, 1, 1, 115,  None),
    ("Demo Donor Tanvi (A-)",  "Student",      "tanvi.demo@example.invalid",  "9000000019", "2003-07-13", "A-",  "Sector 19 Demo Town", "Female", 51.0, "9000000019", "Demo Terrace (45 km)",        31.4900, 77.2050, 0, 1, None, None),  # Unverified -> skipped!
    ("Demo Donor Manav (O+)",  "Shopkeeper",   "manav.demo@example.invalid",  "9000000020", "1990-12-19", "O+",  "Sector 20 Demo Town", "Male",   76.0, "9000000020", "Demo Junction (9 km)",        31.1680, 77.1600, 1, 1, 260,  None),
]


def _ensure_req(cur, ticket, name, bg, comp, units, hosp, loc, lat, lng, phone, email, msg, status, verified_by=None, created_dt=None, needed_dt=None):
    cur.execute("SELECT id FROM blood_requests WHERE ticket_id = %s", (ticket,))
    row = cur.fetchone()
    if row:
        return row[0]
    created_s = created_dt.strftime("%Y-%m-%d %H:%M:%S") if created_dt else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    needed_s = needed_dt.strftime("%Y-%m-%d %H:%M:%S") if needed_dt else None
    cur.execute(
        """
        INSERT INTO blood_requests
        (ticket_id, requester_name, blood_group, component, units, hospital, location,
         latitude, longitude, phone, email, message, needed_by, status, verified_by, created_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (ticket, name, bg, comp, units, hosp, loc, lat, lng, phone, email, msg, needed_s, status, verified_by, created_s),
    )
    return cur.lastrowid


def _ensure_alert(cur, req_id, donor_id, donor_email, wave, radius_km, score, sent_dt, status, response=None, arrived=False, donated=False):
    cur.execute("SELECT id FROM alerts WHERE request_id = %s AND donor_id = %s", (req_id, donor_id))
    if cur.fetchone():
        return
    sent_s = sent_dt.strftime("%Y-%m-%d %H:%M:%S")
    exp_s = (sent_dt + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
    resp_s = (sent_dt + timedelta(minutes=4)).strftime("%Y-%m-%d %H:%M:%S") if response else None
    arr_s = (sent_dt + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S") if arrived else None
    don_s = (sent_dt + timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S") if donated else None
    cur.execute(
        """
        INSERT INTO alerts
        (request_id, donor_id, donor_email, wave, radius_km, score, sent_at, expires_at,
         response, responded_at, arrived_at, donated_at, status)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (req_id, donor_id, donor_email, wave, radius_km, score, sent_s, exp_s, response, resp_s, arr_s, don_s, status),
    )
    if response in ("YES", "NO"):
        cur.execute("SELECT id FROM donor_responses WHERE request_id = %s AND donor_email = %s", (req_id, donor_email))
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO donor_responses (request_id, donor_email, response, responded_at) VALUES (%s,%s,%s,%s)",
                (req_id, donor_email, response, resp_s),
            )


def seed():
    if get_backend() == "sqlite":
        init_sqlite_schema()

    db = get_db()
    cur = db.cursor()
    today = date.today()
    now = datetime.now().replace(microsecond=0)
    pw_hash = generate_password_hash("DemoPass@123")

    donor_ids: dict[str, int] = {}
    for d in DEMO_DONORS:
        (name, occ, email, phone, dob, bg, addr, gender, wt, wa, loc, lat, lng, ver, avail, days_ago, def_days) = d
        last_don = (today - timedelta(days=days_ago)).isoformat() if days_ago is not None else None
        def_until = (today + timedelta(days=def_days)).isoformat() if def_days is not None else None
        cur.execute("SELECT id FROM donors WHERE email = %s", (email,))
        existing = cur.fetchone()
        if existing:
            donor_ids[email] = existing[0]
            continue
        cur.execute(
            """
            INSERT INTO donors
            (full_name, occupation, email, phone, dob, blood_group, permanent_address,
             gender, weight, whatsapp_number, current_location, latitude, longitude,
             verified, available, deferred_until, last_donation_date, password_code,
             age_consent, donation_consent)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,1)
            """,
            (name, occ, email, phone, dob, bg, addr, gender, wt, wa, loc, lat, lng, ver, avail, def_until, last_don, pw_hash),
        )
        donor_ids[email] = cur.lastrowid

    # --- Pending demo requests for live showcase ---
    _ensure_req(cur, "TKT-DEMO0001", "Demo Patient Request", "A+", "WHOLE_BLOOD", 1, "Demo Government Hospital", "Demo City", 31.1048, 77.1734, "9000000099", "requester.demo@example.invalid", "Demo urgent red-cell request awaiting coordinator verification.", "PENDING_VERIFICATION", created_dt=now - timedelta(hours=2), needed_dt=now + timedelta(hours=12))
    _ensure_req(cur, "TKT-DEMO-PLT1", "Demo Platelet Case", "B+", "PLATELET", 2, "Demo Government Hospital", "Demo City", 31.1048, 77.1734, "9000000098", "plt.demo@example.invalid", "Platelet request — escalates directly to coordinator.", "PENDING_VERIFICATION", created_dt=now - timedelta(hours=1), needed_dt=now + timedelta(hours=8))
    _ensure_req(cur, "TKT-DEMO-PLS1", "Demo Plasma Case", "AB+", "PLASMA", 2, "Demo Medical College", "Demo City", 31.1120, 77.1800, "9000000097", "pls.demo@example.invalid", "Plasma request — escalates directly to coordinator.", "PENDING_VERIFICATION", created_dt=now - timedelta(minutes=40), needed_dt=now + timedelta(hours=18))
    _ensure_req(cur, "TKT-DEMO-ONEG", "Demo Emergency O-", "O-", "WHOLE_BLOOD", 2, "Demo Government Hospital", "Demo City", 31.1048, 77.1734, "9000000096", "oneg.demo@example.invalid", "High-priority O- whole blood request.", "PENDING_VERIFICATION", created_dt=now - timedelta(minutes=20), needed_dt=now + timedelta(hours=6))

    # --- Past closed requests + varied alerts so Feature 6 response scores look realistic immediately! ---
    h1 = _ensure_req(cur, "TKT-HIST-001", "Past Demo Case 1", "A+", "WHOLE_BLOOD", 1, "Demo Government Hospital", "Demo City", 31.1048, 77.1734, "9000000081", "hist1@example.invalid", "Completed past request.", "FULFILLED", verified_by="coordinator@example.org", created_dt=now - timedelta(days=190))
    h2 = _ensure_req(cur, "TKT-HIST-002", "Past Demo Case 2", "O+", "WHOLE_BLOOD", 2, "Demo District Hospital", "Demo City", 31.1150, 77.1750, "9000000082", "hist2@example.invalid", "Completed past request.", "FULFILLED", verified_by="coordinator@example.org", created_dt=now - timedelta(days=160))
    h3 = _ensure_req(cur, "TKT-HIST-003", "Past Demo Case 3", "O-", "WHOLE_BLOOD", 1, "Demo Government Hospital", "Demo City", 31.1048, 77.1734, "9000000083", "hist3@example.invalid", "Completed past request.", "CLOSED", verified_by="coordinator@example.org", created_dt=now - timedelta(days=130))
    h4 = _ensure_req(cur, "TKT-HIST-004", "Past Demo Case 4", "B+", "PRBC", 1, "Demo Medical College", "Demo City", 31.1100, 77.1820, "9000000084", "hist4@example.invalid", "Completed past request.", "FULFILLED", verified_by="coordinator@example.org", created_dt=now - timedelta(days=95))

    hist_alerts = [
        # Highly reliable donors (accepted + arrived/donated)
        (h1, "asha.demo@example.invalid",   1, 10, 0.89, now - timedelta(days=190), "DONATED",  "YES", True,  True),
        (h2, "asha.demo@example.invalid",   1, 10, 0.91, now - timedelta(days=160), "DONATED",  "YES", True,  True),
        (h3, "asha.demo@example.invalid",   1, 10, 0.94, now - timedelta(days=130), "DONATED",  "YES", True,  True),
        (h1, "meera.demo@example.invalid",  1, 10, 0.88, now - timedelta(days=190), "DONATED",  "YES", True,  True),
        (h2, "meera.demo@example.invalid",  1, 10, 0.82, now - timedelta(days=160), "ARRIVED",  "YES", True,  False),
        (h2, "vikram.demo@example.invalid", 1, 10, 0.85, now - timedelta(days=160), "DONATED",  "YES", True,  True),
        (h4, "vikram.demo@example.invalid", 1, 10, 0.80, now - timedelta(days=95),  "DECLINED", "NO",  False, False),
        # Mixed donors
        (h1, "kabir.demo@example.invalid",  1, 10, 0.77, now - timedelta(days=190), "ACCEPTED", "YES", False, False),
        (h2, "kabir.demo@example.invalid",  2, 10, 0.71, now - timedelta(days=160), "ACCEPTED", "YES", False, False),  # Accepts but no-show
        (h3, "priya.demo@example.invalid",  1, 25, 0.68, now - timedelta(days=130), "DONATED",  "YES", True,  True),
        (h4, "priya.demo@example.invalid",  1, 25, 0.66, now - timedelta(days=95),  "EXPIRED",  None,  False, False),
        (h4, "rahul.demo@example.invalid",  1, 10, 0.84, now - timedelta(days=95),  "DONATED",  "YES", True,  True),
        (h2, "manav.demo@example.invalid",  1, 10, 0.79, now - timedelta(days=160), "DONATED",  "YES", True,  True),
        (h4, "manav.demo@example.invalid",  1, 10, 0.76, now - timedelta(days=95),  "ARRIVED",  "YES", True,  False),
        # Low-response donors
        (h1, "dev.demo@example.invalid",    2, 25, 0.61, now - timedelta(days=190), "DECLINED", "NO",  False, False),
        (h2, "dev.demo@example.invalid",    2, 25, 0.58, now - timedelta(days=160), "EXPIRED",  None,  False, False),
        (h4, "dev.demo@example.invalid",    2, 25, 0.55, now - timedelta(days=95),  "DECLINED", "NO",  False, False),
        (h3, "arjun.demo@example.invalid",  3, 50, 0.52, now - timedelta(days=130), "EXPIRED",  None,  False, False),
        (h4, "nikhil.demo@example.invalid", 3, 50, 0.49, now - timedelta(days=95),  "DECLINED", "NO",  False, False),
        (h1, "ananya.demo@example.invalid", 1, 10, 0.72, now - timedelta(days=190), "DONATED",  "YES", True,  True),
        (h3, "karan.demo@example.invalid",  1, 10, 0.69, now - timedelta(days=130), "ACCEPTED", "YES", False, False),
        (h4, "pooja.demo@example.invalid",  2, 50, 0.62, now - timedelta(days=95),  "DONATED",  "YES", True,  True),
    ]
    for req_id, em, wave, rad, sc, s_dt, st, resp, arr, don in hist_alerts:
        if em in donor_ids:
            _ensure_alert(cur, req_id, donor_ids[em], em, wave, rad, sc, s_dt, st, resp, arr, don)

    # --- Varied slots across hospital + 2 camps (CAMP2026 & WINTER26) ---
    tomorrow = now + timedelta(days=1)
    slot_specs = [
        ("Demo Government Hospital Blood Centre", tomorrow.replace(hour=9, minute=30, second=0), 3, None),
        ("Demo Government Hospital Blood Centre", tomorrow.replace(hour=11, minute=0, second=0), 2, None),
        ("Demo Government Hospital Blood Centre", tomorrow.replace(hour=14, minute=30, second=0), 4, None),
        ("Demo Government Hospital Blood Centre", (tomorrow + timedelta(days=1)).replace(hour=10, minute=0, second=0), 1, None),  # 1-slot race demo!
        ("Demo College Blood Donation Camp", (tomorrow + timedelta(days=1)).replace(hour=10, minute=0, second=0), 5, "CAMP2026"),
        ("Demo College Blood Donation Camp", (tomorrow + timedelta(days=1)).replace(hour=12, minute=0, second=0), 5, "CAMP2026"),
        ("Demo Winter Sports Ground Camp", (tomorrow + timedelta(days=3)).replace(hour=9, minute=0, second=0), 10, "WINTER26"),
        ("Demo Winter Sports Ground Camp", (tomorrow + timedelta(days=3)).replace(hour=13, minute=0, second=0), 10, "WINTER26"),
    ]
    slot_ids = []
    for place, start_dt, cap, camp in slot_specs:
        start_s = start_dt.strftime("%Y-%m-%d %H:%M:%S")
        cur.execute("SELECT id FROM slots WHERE place = %s AND start_time = %s", (place, start_s))
        existing = cur.fetchone()
        if existing:
            slot_ids.append(existing[0])
            continue
        cur.execute(
            "INSERT INTO slots (place, start_time, end_time, capacity, camp_code, is_active) VALUES (%s,%s,%s,%s,%s,1)",
            (place, start_s, (start_dt + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"), cap, camp),
        )
        slot_ids.append(cur.lastrowid)

    # --- Sample bookings so appointments table isn't empty ---
    sample_appts = [
        ("isha.demo@example.invalid", slot_ids[0], "CONFIRMED"),
        ("ananya.demo@example.invalid", slot_ids[4], "BOOKED"),
        ("pooja.demo@example.invalid", slot_ids[6], "CONFIRMED"),
    ]
    for em, sid, st in sample_appts:
        cur.execute("SELECT id FROM appointments WHERE donor_email = %s AND slot_id = %s", (em, sid))
        if not cur.fetchone() and em in donor_ids:
            cur.execute(
                "INSERT INTO appointments (donor_id, donor_email, slot_id, status) VALUES (%s,%s,%s,%s)",
                (donor_ids[em], em, sid, st),
            )

    # --- Sample feedback entries ---
    sample_feedback = [
        ("Demo Visitor One", "vis1@example.invalid", "Very smooth demo flow and clear privacy protection on the notice board."),
        ("Demo Visitor Two", "vis2@example.invalid", "Loved the Hindi and English helpdesk answers and camp QR booking."),
        ("Demo Visitor Three", "vis3@example.invalid", "Demand vs supply bar chart makes shortages easy to spot immediately."),
    ]
    for fname, femail, fmsg in sample_feedback:
        cur.execute("SELECT id FROM feedback WHERE email = %s AND message = %s", (femail, fmsg))
        if not cur.fetchone():
            cur.execute("INSERT INTO feedback (name, email, message) VALUES (%s,%s,%s)", (fname, femail, fmsg))

    db.commit()
    cur.close()
    db.close()
    print("✅ Seeded rich synthetic demo data:")
    print(f"   - {len(DEMO_DONORS)} made-up donors across all 8 blood groups (password: DemoPass@123)")
    print("   - 4 pending requests (WHOLE_BLOOD, PLATELET, PLASMA, O-) + 4 historical closed requests")
    print(f"   - {len(hist_alerts)} past alert outcomes for realistic Reply / Turn-up estimates")
    print(f"   - {len(slot_specs)} slots (hospital + camps CAMP2026 & WINTER26) + 3 bookings + 3 feedback items")


if __name__ == "__main__":
    seed()
