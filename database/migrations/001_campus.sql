CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE rooms(
    room_id TEXT PRIMARY KEY,
    room_name TEXT NOT NULL,
    building TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK(capacity > 0),
    equipment TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
    requires_lab INTEGER NOT NULL CHECK(requires_lab IN (0, 1)),
    distance_to_library INTEGER NOT NULL CHECK(distance_to_library >= 0),
    noise_level INTEGER NOT NULL CHECK(noise_level BETWEEN 1 AND 5)
);

CREATE TABLE bookings(
    booking_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    room_id TEXT NOT NULL REFERENCES rooms(room_id),
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    start_ts INTEGER GENERATED ALWAYS AS (unixepoch(start_at || '+08:00')) VIRTUAL NOT NULL,
    end_ts INTEGER GENERATED ALWAYS AS (unixepoch(end_at || '+08:00')) VIRTUAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'CONFIRMED' COLLATE NOCASE CHECK(status IN ('CONFIRMED','CANCELLED')),
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    CHECK(start_ts < end_ts)
);
CREATE INDEX booking_times ON bookings(room_id, status, start_at, end_at);
