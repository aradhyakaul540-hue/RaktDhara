-- RaktDhara Demo Schema (SQLite 3)
-- Mirrors schema_mysql.sql for zero-setup local demos and automated tests.

CREATE TABLE IF NOT EXISTS donors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    occupation TEXT,
    email TEXT NOT NULL UNIQUE,
    phone TEXT NOT NULL,
    dob TEXT NOT NULL,
    blood_group TEXT NOT NULL,
    permanent_address TEXT NOT NULL,
    gender TEXT NOT NULL,
    weight REAL NOT NULL,
    whatsapp_number TEXT,
    current_location TEXT,
    latitude REAL DEFAULT NULL,
    longitude REAL DEFAULT NULL,
    verified INTEGER DEFAULT 0,
    available INTEGER DEFAULT 1,
    deferred_until TEXT DEFAULT NULL,
    last_donation_date TEXT DEFAULT NULL,
    last_alerted_at TEXT DEFAULT NULL,
    password_code TEXT DEFAULT NULL,
    age_consent INTEGER DEFAULT 0,
    donation_consent INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS otp_verification (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    otp TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS blood_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL UNIQUE,
    requester_name TEXT NOT NULL,
    blood_group TEXT NOT NULL,
    component TEXT NOT NULL DEFAULT 'WHOLE_BLOOD',
    units INTEGER NOT NULL DEFAULT 1,
    hospital TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL,
    latitude REAL DEFAULT NULL,
    longitude REAL DEFAULT NULL,
    phone TEXT NOT NULL,
    email TEXT NOT NULL,
    message TEXT,
    needed_by TEXT DEFAULT NULL,
    status TEXT DEFAULT 'PENDING_VERIFICATION',
    verified_by TEXT DEFAULT NULL,
    verified_at TEXT DEFAULT NULL,
    current_wave INTEGER DEFAULT 0,
    current_radius_km INTEGER DEFAULT 10,
    next_wave_at TEXT DEFAULT NULL,
    escalated_at TEXT DEFAULT NULL,
    escalation_reason TEXT DEFAULT NULL,
    requester_closed INTEGER DEFAULT 0,
    donor_closed INTEGER DEFAULT 0,
    closed_at TEXT DEFAULT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS donor_responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    donor_email TEXT NOT NULL,
    response TEXT NOT NULL CHECK(response IN ('YES', 'NO')),
    responded_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE,
    UNIQUE(request_id, donor_email)
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    donor_id INTEGER NOT NULL,
    donor_email TEXT NOT NULL,
    wave INTEGER NOT NULL,
    radius_km INTEGER NOT NULL,
    score REAL DEFAULT 0,
    sent_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    response TEXT DEFAULT NULL,
    responded_at TEXT DEFAULT NULL,
    arrived_at TEXT DEFAULT NULL,
    donated_at TEXT DEFAULT NULL,
    status TEXT NOT NULL DEFAULT 'SENT',
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    UNIQUE(request_id, donor_id)
);

CREATE TABLE IF NOT EXISTS action_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    jti TEXT NOT NULL UNIQUE,
    purpose TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT DEFAULT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    category TEXT DEFAULT 'GENERAL',
    links_json TEXT DEFAULT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    place TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT DEFAULT NULL,
    capacity INTEGER NOT NULL,
    camp_code TEXT DEFAULT NULL,
    is_active INTEGER DEFAULT 1,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    donor_email TEXT NOT NULL,
    slot_id INTEGER NOT NULL,
    request_id INTEGER DEFAULT NULL,
    status TEXT NOT NULL DEFAULT 'BOOKED',
    reminded_at TEXT DEFAULT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    FOREIGN KEY (slot_id) REFERENCES slots(id) ON DELETE CASCADE,
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_id INTEGER NOT NULL,
    donor_email TEXT NOT NULL,
    alert_id INTEGER DEFAULT NULL,
    appointment_id INTEGER DEFAULT NULL,
    donated_date TEXT NOT NULL,
    next_eligible_date TEXT NOT NULL,
    aftercare_sent_at TEXT DEFAULT NULL,
    checkin_sent_at TEXT DEFAULT NULL,
    checkin_response TEXT DEFAULT NULL,
    checkin_responded_at TEXT DEFAULT NULL,
    staff_flagged INTEGER DEFAULT 0,
    flag_resolved INTEGER DEFAULT 0,
    eligibility_reminder_sent_at TEXT DEFAULT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE
);

-- Feature 1 & 2: Synthetic demand forecasting, stock & camp history
CREATE TABLE IF NOT EXISTS demand_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start TEXT NOT NULL,
    blood_group TEXT NOT NULL,
    component TEXT NOT NULL,
    units_requested INTEGER NOT NULL DEFAULT 0,
    units_issued INTEGER NOT NULL DEFAULT 0,
    is_synthetic INTEGER DEFAULT 1,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    UNIQUE(week_start, blood_group, component)
);

CREATE TABLE IF NOT EXISTS blood_stock (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    blood_group TEXT NOT NULL,
    component TEXT NOT NULL,
    units_available INTEGER NOT NULL DEFAULT 0,
    is_synthetic INTEGER DEFAULT 1,
    updated_at TEXT DEFAULT (datetime('now', 'localtime')),
    UNIQUE(blood_group, component)
);

CREATE TABLE IF NOT EXISTS camp_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    place TEXT NOT NULL,
    camp_month INTEGER NOT NULL,
    camp_year INTEGER NOT NULL,
    units_collected INTEGER NOT NULL DEFAULT 0,
    is_synthetic INTEGER DEFAULT 1,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    UNIQUE(place, camp_month, camp_year)
);
