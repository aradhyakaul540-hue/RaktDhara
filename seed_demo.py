"""
Seed script with STRICTLY MADE-UP donor, request, slot, and camp data for local demo.
Never uses real people, real phone numbers, or real emails.
"""

from datetime import date, datetime, timedelta
from werkzeug.security import generate_password_hash

from db import get_db, init_sqlite_schema, get_backend


DEMO_DONORS = [
    # (name, occupation, email, phone, dob, bg, address, gender, weight, wa, loc, lat, lng, verified, avail, last_don_days_ago, deferred_days)
    ("Demo Donor Asha (O-)", "Teacher", "asha.demo@example.invalid", "9000000001", "1996-04-12", "O-", "Sector 1 Demo Town", "Female", 58.0, "9000000001", "Near Demo Hospital (2 km)", 31.1048, 77.1734, 1, 1, 150, None),
    ("Demo Donor Vikram (O+)", "Student", "vikram.demo@example.invalid", "9000000002", "2001-08-20", "O+", "Sector 2 Demo Town", "Male", 68.0, "9000000002", "Demo Mall Area (4 km)", 31.1200, 77.1850, 1, 1, 120, None),
    ("Demo Donor Meera (A+)", "Engineer", "meera.demo@example.invalid", "9000000003", "1994-02-15", "A+", "Sector 3 Demo Town", "Female", 55.0, "9000000003", "Demo East (3 km)", 31.1150, 77.1900, 1, 1, 200, None),
    ("Demo Donor Kabir (A+)", "Student", "kabir.demo@example.invalid", "9000000004", "2000-11-05", "A+", "Sector 4 Demo Town", "Male", 72.0, "9000000004", "Demo North (6 km)", 31.1450, 77.1700, 1, 1, 100, None),
    ("Demo Donor Priya (O+)", "Nurse", "priya.demo@example.invalid", "9000000005", "1995-07-01", "O+", "Sector 5 Demo Town", "Female", 54.0, "9000000005", "Demo South (18 km)", 31.2600, 77.2100, 1, 1, 180, None),
    ("Demo Donor Rohan (B+)", "Merchant", "rohan.demo@example.invalid", "9000000006", "1992-09-25", "B+", "Sector 6 Demo Town", "Male", 75.0, "9000000006", "Demo West (32 km)", 31.3800, 77.1200, 1, 1, 30, None),  # Donated 30d ago -> NEVER alerted!
    ("Demo Donor Sanya (A+)", "Designer", "sanya.demo@example.invalid", "9000000007", "1998-01-19", "A+", "Sector 7 Demo Town", "Female", 52.0, "9000000007", "Demo Hill (8 km)", 31.1580, 77.2100, 1, 1, 100, None),  # Female 100d < 120d -> NEVER alerted!
    ("Demo Donor Dev (A+)", "Driver", "dev.demo@example.invalid", "9000000008", "1990-05-30", "A+", "Sector 8 Demo Town", "Male", 70.0, "9000000008", "Demo Valley (15 km)", 31.2300, 77.1600, 1, 1, 160, None),
    ("Demo Donor Neha (AB+)", "Teacher", "neha.demo@example.invalid", "9000000009", "1997-12-03", "AB+", "Sector 9 Demo Town", "Female", 60.0, "9000000009", "Demo Park (12 km)", 31.2000, 77.1900, 1, 1, None, 14),  # Deferred -> NEVER alerted!
    ("Demo Donor Arjun (O-)", "Analyst", "arjun.demo@example.invalid", "9000000010", "1993-03-11", "O-", "Sector 10 Demo Town", "Male", 74.0, "9000000010", "Demo Ridge (40 km)", 31.4500, 77.1700, 1, 1, 210, None),
]


def seed():
    if get_backend() == "sqlite":
        init_sqlite_schema()

    db = get_db()
    cur = db.cursor()
    today = date.today()
    pw_hash = generate_password_hash("DemoPass@123")

    for d in DEMO_DONORS:
        (name, occ, email, phone, dob, bg, addr, gender, wt, wa, loc, lat, lng, ver, avail, days_ago, def_days) = d
        last_don = (today - timedelta(days=days_ago)).isoformat() if days_ago is not None else None
        def_until = (today + timedelta(days=def_days)).isoformat() if def_days is not None else None
        cur.execute("SELECT id FROM donors WHERE email = %s", (email,))
        if cur.fetchone():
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

    # Seed one unverified demo blood request (so coordinator can click Verify in demo)
    cur.execute("SELECT id FROM blood_requests WHERE ticket_id = 'TKT-DEMO0001'")
    if not cur.fetchone():
        cur.execute(
            """
            INSERT INTO blood_requests
            (ticket_id, requester_name, blood_group, component, units, hospital, location,
             latitude, longitude, phone, email, message, needed_by, status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING_VERIFICATION')
            """,
            (
                "TKT-DEMO0001",
                "Demo Patient Request",
                "A+",
                "WHOLE_BLOOD",
                1,
                "Demo Government Hospital",
                "Demo City",
                31.1048,
                77.1734,
                "9000000099",
                "requester.demo@example.invalid",
                "Demo urgent red-cell request awaiting coordinator verification.",
                (datetime.now() + timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )

    # Seed demo camp & hospital appointment slots
    cur.execute("SELECT COUNT(*) FROM slots")
    if cur.fetchone()[0] == 0:
        tomorrow = datetime.now() + timedelta(days=1)
        slots = [
            ("Demo Government Hospital Blood Centre", tomorrow.replace(hour=9, minute=30, second=0, microsecond=0), 3, None),
            ("Demo Government Hospital Blood Centre", tomorrow.replace(hour=11, minute=0, second=0, microsecond=0), 2, None),
            ("Demo College Blood Donation Camp", (tomorrow + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0), 5, "CAMP2026"),
            ("Demo College Blood Donation Camp", (tomorrow + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0), 5, "CAMP2026"),
        ]
        for place, start_dt, cap, camp in slots:
            cur.execute(
                "INSERT INTO slots (place, start_time, end_time, capacity, camp_code, is_active) VALUES (%s,%s,%s,%s,%s,1)",
                (place, start_dt.strftime("%Y-%m-%d %H:%M:%S"), (start_dt + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"), cap, camp),
            )

    db.commit()
    cur.close()
    db.close()
    print("✅ Seeded made-up demo data (10 donors, 1 pending request, 4 slots incl. camp CAMP2026).")
    print("   Demo donor login password: DemoPass@123 (e.g. asha.demo@example.invalid)")


if __name__ == "__main__":
    seed()
