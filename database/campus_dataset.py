"""Build the shared simulated campus dataset using only the Python standard library."""
import argparse
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from field_contract import EQUIPMENT_LABELS, ROOM_FIELDS, SCHEMA_VERSION, validate_seed

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "local" / "campus-v1.sqlite"
DEMO_DATE = date(2026, 10, 20)
TZ = timezone(timedelta(hours=8))
VERSION = "campus_shared_v1"
POLICY = json.loads((ROOT / "policies.json").read_text(encoding="utf-8"))


def scenario_now():
    value = os.environ.get("CAMPUS_NOW")
    if not value:
        return datetime.combine(DEMO_DATE, time(9), TZ)
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("CAMPUS_NOW requires a timezone offset")
    return moment.astimezone(TZ)


MIGRATIONS = (ROOT / "migrations/001_campus.sql", ROOT / "migrations/002_agent_state.sql")


def apply_migration(con, file):
    statement = ""
    for line in file.read_text(encoding="utf-8").splitlines(True):
        statement += line
        if sqlite3.complete_statement(statement):
            con.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError(f"Incomplete SQL statement in {file.name}")


def schema_objects(con):
    rows = con.execute("SELECT name,sql FROM sqlite_schema WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'")
    return {name: " ".join(sql.split()) for name, sql in rows}


def check_schema(con):
    with closing(sqlite3.connect(":memory:")) as expected:
        for migration in MIGRATIONS:
            apply_migration(expected, migration)
        actual = schema_objects(con)
        for name, definition in schema_objects(expected).items():
            if actual.get(name) != definition:
                raise ValueError(f"{SCHEMA_VERSION}: missing or incompatible database object {name}")


def load_seed():
    rooms = json.loads((ROOT / "seed/rooms.json").read_text(encoding="utf-8"))
    daily = json.loads((ROOT / "seed/daily_bookings.json").read_text(encoding="utf-8"))
    validate_seed(rooms, daily, POLICY)
    return rooms, daily


def read_rooms(con):
    rows = con.execute(f"SELECT {', '.join(ROOM_FIELDS)} FROM rooms ORDER BY building, room_id")
    result = []
    for row in rows:
        room = dict(zip(ROOM_FIELDS, row, strict=True))
        room["equipment"] = json.loads(room["equipment"])
        for key in ("enabled", "requires_lab"):
            room[key] = bool(room[key])
        result.append(room)
    return result


def read_occupancy(con, start_at, end_at):
    columns = ("room_id", "start_at", "end_at")
    rows = con.execute("""SELECT room_id,start_at,end_at FROM bookings
                          WHERE status='CONFIRMED' AND start_at < ? AND end_at > ?
                          ORDER BY room_id,start_at""", (end_at, start_at))
    return [dict(zip(columns, row, strict=True)) for row in rows]


def initialize(path, base_date=None, *, reset=False, require_new=False):
    """Create once, or reuse an existing dataset with its original dates and bookings."""
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, isolation_level=None, timeout=15)) as con, con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables:
            if require_new and not reset:
                raise FileExistsError(f"Dataset already exists at {path}")
            meta = dict(con.execute("SELECT key,value FROM metadata")) if "metadata" in tables else {}
            if meta.get("dataset") != VERSION or meta.get("rule_version") != POLICY["version"]:
                raise ValueError(f"Incompatible dataset at {path}. Select a new file to initialize.")
            if meta.get("schema_version") not in (None, SCHEMA_VERSION):
                raise ValueError(f"Unsupported schema version: {meta['schema_version']}")
            if "schema_version" not in meta:
                apply_migration(con, MIGRATIONS[1])
            check_schema(con)
            if "schema_version" not in meta:
                con.execute("INSERT INTO metadata VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
                meta["schema_version"] = SCHEMA_VERSION
            if not reset:
                if base_date and meta["base_date"] != base_date.isoformat():
                    raise ValueError(f"Database starts on {meta['base_date']}. Select a new file for other dates.")
                return meta
            state_tables = ("user_preferences", "task_runs", "pending_actions", "tool_events", "messages")
            if (tables - {"rooms", "bookings", "metadata", "sqlite_sequence", *state_tables}
                    or any(con.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in state_tables)
                    or con.execute("SELECT 1 FROM bookings WHERE user_id != 'seed' LIMIT 1").fetchone()):
                raise ValueError("This database contains application state. Select a new file for a fresh dataset.")
            for table in ("bookings", "rooms", "metadata"):
                con.execute(f"DELETE FROM {table}")
        else:
            for migration in MIGRATIONS:
                apply_migration(con, migration)
        rooms, daily = load_seed()
        base_date = base_date or scenario_now().date()
        days = POLICY["rules"]["horizon_days"]
        meta = dict(dataset=VERSION, schema_version=SCHEMA_VERSION, base_date=base_date.isoformat(), horizon_days=str(days),
                    rule_version=POLICY["version"])
        con.executemany("INSERT INTO metadata VALUES (?,?)", meta.items())
        for room in rooms:
            con.execute("""INSERT INTO rooms(room_id,room_name,building,capacity,equipment,enabled,\n                        requires_lab,distance_to_library,noise_level) VALUES (:room_id,:room_name,:building,:capacity,:equipment,
                        :enabled,:requires_lab,:distance_to_library,:noise_level)""",
                        {**room, "equipment": json.dumps(room["equipment"])})
        per_room = Counter(item["room_id"] for item in daily)
        for offset in range(days):
            day = base_date + timedelta(days=offset)
            for index, item in enumerate(daily):
                room = item["room_id"]
                key = f"demo_{offset}_{room}"
                if per_room[room] > 1:
                    key = f"demo_multi_{offset}_{index}"
                start = datetime.combine(day, time.fromisoformat(item["start"])).isoformat()
                end = datetime.combine(day, time.fromisoformat(item["end"])).isoformat()
                con.execute("""INSERT INTO bookings(booking_id,user_id,room_id,start_at,end_at,status,
                            idempotency_key,created_at) VALUES (?,'seed',?,?,?,?,?,?)""",
                            (key, room, start, end, item["status"], key, base_date.isoformat() + "T00:00:00"))
        return meta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--base-date", type=date.fromisoformat)
    parser.add_argument("--check", action="store_true", help="Validate seed files and the selected database without writing")
    args = parser.parse_args()
    if args.check:
        load_seed()
        with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            check_schema(con)
            meta = dict(con.execute("SELECT key,value FROM metadata"))
            if meta.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("Run the initializer to upgrade the database schema")
        print(f"{SCHEMA_VERSION}: database fields and seed files validated")
    else:
        print(args.db.resolve(), initialize(args.db, args.base_date))
