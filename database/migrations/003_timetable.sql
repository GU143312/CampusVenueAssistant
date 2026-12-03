CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE rooms(
    room_id TEXT PRIMARY KEY, room_name TEXT NOT NULL, building TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK(capacity>0), equipment TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), requires_lab INTEGER NOT NULL CHECK(requires_lab IN (0,1)),
    socket_type TEXT NOT NULL, socket_count TEXT NOT NULL, route_note TEXT NOT NULL
);
CREATE TABLE timetable(
    room_id TEXT NOT NULL REFERENCES rooms, start_at TEXT NOT NULL, end_at TEXT NOT NULL,
    kind TEXT NOT NULL, seats INTEGER CHECK(seats>0), CHECK(start_at<end_at),
    CHECK((kind='Shared study')=(seats IS NOT NULL))
);
CREATE INDEX timetable_times ON timetable(room_id,start_at,end_at);
CREATE TABLE bookings(
    booking_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, room_id TEXT NOT NULL REFERENCES rooms,
    start_at TEXT NOT NULL, end_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'CONFIRMED'
    CHECK(status IN ('CONFIRMED','CANCELLED')), idempotency_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK(purpose IN ('study','discussion')), seats INTEGER NOT NULL CHECK(seats>0),
    plan_id TEXT NOT NULL, CHECK(start_at<end_at)
);
CREATE INDEX booking_times ON bookings(room_id,status,start_at,end_at);
