-- RaktDhara Demo Schema (MySQL 8.0+)
-- NOTE: Aadhaar, health_condition, medications, and travel_history are intentionally removed.
-- The app never decides medical fitness, never diagnoses, and never replaces blood centre screening.

CREATE DATABASE IF NOT EXISTS uit_bloodbank22 CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE uit_bloodbank22;

CREATE TABLE IF NOT EXISTS donors (
    id INT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(150) NOT NULL,
    occupation VARCHAR(100),
    email VARCHAR(150) NOT NULL UNIQUE,
    phone VARCHAR(20) NOT NULL,
    dob DATE NOT NULL,
    blood_group VARCHAR(5) NOT NULL,
    permanent_address TEXT NOT NULL,
    gender VARCHAR(20) NOT NULL,
    weight FLOAT NOT NULL,
    whatsapp_number VARCHAR(20),
    current_location VARCHAR(255),
    latitude DECIMAL(10, 8) DEFAULT NULL,
    longitude DECIMAL(11, 8) DEFAULT NULL,
    verified BOOLEAN DEFAULT FALSE,
    available BOOLEAN DEFAULT TRUE,
    deferred_until DATE DEFAULT NULL,
    last_donation_date DATE DEFAULT NULL,
    last_alerted_at DATETIME DEFAULT NULL,
    password_code VARCHAR(255) DEFAULT NULL,
    age_consent BOOLEAN DEFAULT FALSE,
    donation_consent BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS otp_verification (
    id INT AUTO_INCREMENT PRIMARY KEY,
    email VARCHAR(150) NOT NULL UNIQUE,
    otp VARCHAR(10) NOT NULL,
    expires_at DATETIME NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS blood_requests (
    id INT AUTO_INCREMENT PRIMARY KEY,
    ticket_id VARCHAR(50) NOT NULL UNIQUE,
    requester_name VARCHAR(150) NOT NULL,
    blood_group VARCHAR(5) NOT NULL,
    component VARCHAR(20) NOT NULL DEFAULT 'WHOLE_BLOOD',
    units INT NOT NULL DEFAULT 1,
    hospital VARCHAR(255) NOT NULL DEFAULT '',
    location VARCHAR(255) NOT NULL,
    latitude DECIMAL(10, 8) DEFAULT NULL,
    longitude DECIMAL(11, 8) DEFAULT NULL,
    phone VARCHAR(20) NOT NULL,
    email VARCHAR(150) NOT NULL,
    message TEXT,
    needed_by DATETIME DEFAULT NULL,
    status VARCHAR(30) DEFAULT 'PENDING_VERIFICATION',
    verified_by VARCHAR(150) DEFAULT NULL,
    verified_at DATETIME DEFAULT NULL,
    current_wave INT DEFAULT 0,
    current_radius_km INT DEFAULT 10,
    next_wave_at DATETIME DEFAULT NULL,
    escalated_at DATETIME DEFAULT NULL,
    escalation_reason VARCHAR(255) DEFAULT NULL,
    requester_closed BOOLEAN DEFAULT FALSE,
    donor_closed BOOLEAN DEFAULT FALSE,
    closed_at DATETIME DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS donor_responses (
    id INT AUTO_INCREMENT PRIMARY KEY,
    request_id INT NOT NULL,
    donor_email VARCHAR(150) NOT NULL,
    response ENUM('YES', 'NO') NOT NULL,
    responded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE,
    UNIQUE KEY unique_request_donor (request_id, donor_email)
);

CREATE TABLE IF NOT EXISTS alerts (
    id INT AUTO_INCREMENT PRIMARY KEY,
    request_id INT NOT NULL,
    donor_id INT NOT NULL,
    donor_email VARCHAR(150) NOT NULL,
    wave INT NOT NULL,
    radius_km INT NOT NULL,
    score FLOAT DEFAULT 0,
    sent_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    response VARCHAR(10) DEFAULT NULL,
    responded_at DATETIME DEFAULT NULL,
    arrived_at DATETIME DEFAULT NULL,
    donated_at DATETIME DEFAULT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'SENT',
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    UNIQUE KEY unique_request_donor_alert (request_id, donor_id)
);

CREATE TABLE IF NOT EXISTS action_tokens (
    id INT AUTO_INCREMENT PRIMARY KEY,
    jti VARCHAR(64) NOT NULL UNIQUE,
    purpose VARCHAR(40) NOT NULL,
    payload_json TEXT NOT NULL,
    expires_at DATETIME NOT NULL,
    used_at DATETIME DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS outbox (
    id INT AUTO_INCREMENT PRIMARY KEY,
    recipient VARCHAR(150) NOT NULL,
    subject VARCHAR(255) NOT NULL,
    body TEXT NOT NULL,
    category VARCHAR(40) DEFAULT 'GENERAL',
    links_json TEXT DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS feedback (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    email VARCHAR(150) NOT NULL,
    message TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS slots (
    id INT AUTO_INCREMENT PRIMARY KEY,
    place VARCHAR(255) NOT NULL,
    start_time DATETIME NOT NULL,
    end_time DATETIME DEFAULT NULL,
    capacity INT NOT NULL,
    camp_code VARCHAR(64) DEFAULT NULL,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS appointments (
    id INT AUTO_INCREMENT PRIMARY KEY,
    donor_id INT NOT NULL,
    donor_email VARCHAR(150) NOT NULL,
    slot_id INT NOT NULL,
    request_id INT DEFAULT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'BOOKED',
    reminded_at DATETIME DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
    FOREIGN KEY (slot_id) REFERENCES slots(id) ON DELETE CASCADE,
    FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS followups (
    id INT AUTO_INCREMENT PRIMARY KEY,
    donor_id INT NOT NULL,
    donor_email VARCHAR(150) NOT NULL,
    alert_id INT DEFAULT NULL,
    appointment_id INT DEFAULT NULL,
    donated_date DATE NOT NULL,
    next_eligible_date DATE NOT NULL,
    aftercare_sent_at DATETIME DEFAULT NULL,
    checkin_sent_at DATETIME DEFAULT NULL,
    checkin_response VARCHAR(10) DEFAULT NULL,
    checkin_responded_at DATETIME DEFAULT NULL,
    staff_flagged BOOLEAN DEFAULT FALSE,
    flag_resolved BOOLEAN DEFAULT FALSE,
    eligibility_reminder_sent_at DATETIME DEFAULT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE
);

-- Feature 1 & 2: Synthetic demand forecasting, stock & camp history
CREATE TABLE IF NOT EXISTS demand_history (
    id INT AUTO_INCREMENT PRIMARY KEY,
    week_start DATE NOT NULL,
    blood_group VARCHAR(5) NOT NULL,
    component VARCHAR(20) NOT NULL,
    units_requested INT NOT NULL DEFAULT 0,
    units_issued INT NOT NULL DEFAULT 0,
    is_synthetic BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY unique_week_group_comp (week_start, blood_group, component)
);

CREATE TABLE IF NOT EXISTS blood_stock (
    id INT AUTO_INCREMENT PRIMARY KEY,
    blood_group VARCHAR(5) NOT NULL,
    component VARCHAR(20) NOT NULL,
    units_available INT NOT NULL DEFAULT 0,
    is_synthetic BOOLEAN DEFAULT TRUE,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY unique_stock_group_comp (blood_group, component)
);

CREATE TABLE IF NOT EXISTS camp_history (
    id INT AUTO_INCREMENT PRIMARY KEY,
    place VARCHAR(255) NOT NULL,
    camp_month INT NOT NULL,
    camp_year INT NOT NULL,
    units_collected INT NOT NULL DEFAULT 0,
    is_synthetic BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY unique_camp_place_month_year (place, camp_month, camp_year)
);
