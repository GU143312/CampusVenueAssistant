"""Initialize and refresh the shared two-week teaching timetable."""

import argparse
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from booking_rules import read_occupancy, remaining, reserve, BookingConflictError
from field_contract import EQUIPMENT_LABELS, ROOM_FIELDS, SCHEMA_VERSION

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "local/campus-v2.sqlite"
SEED = ROOT / "seed/timetable.json"
DEMO_DATE = date(2026, 12, 7)
TZ = timezone(timedelta(hours=8))
VERSION = "campus_shared_v2"
POLICY = json.loads((ROOT / "policies.json").read_text(encoding="utf-8"))


def scenario_now():
    value = os.environ.get("CAMPUS_NOW")
    if not value:
        return datetime.combine(DEMO_DATE, time(7, 45), TZ)
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("CAMPUS_NOW requires a timezone offset")
    return moment.astimezone(TZ)


def read_rooms(con):
    rows = con.execute(
        f"SELECT {', '.join(ROOM_FIELDS)} FROM rooms ORDER BY building,room_id"
    )
    result = [dict(zip(ROOM_FIELDS, row, strict=True)) for row in rows]
    for room in result:
        room["equipment"] = json.loads(room["equipment"])
        for key in ("enabled", "requires_lab"):
            room[key] = bool(room[key])
    return result


def initialize(path, base_date=None, *, reset=False, require_new=False, refresh=False):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if base_date and base_date != DEMO_DATE:
        raise ValueError(f"The workbook covers two fixed weeks starting {DEMO_DATE}")
    with closing(sqlite3.connect(path, timeout=15)) as con, con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        tables = {
            row[0]
            for row in con.execute("SELECT name FROM sqlite_schema WHERE type='table'")
        }
        if tables:
            meta = (
                dict(con.execute("SELECT key,value FROM metadata"))
                if "metadata" in tables
                else {}
            )
            if meta.get("schema_version") != SCHEMA_VERSION:
                raise ValueError(
                    f"Existing dataset at {path} uses another schema. Use {DEFAULT_DB} for v2."
                )
            if require_new and not reset:
                raise FileExistsError(path)
            if not (reset or refresh):
                return meta
        else:
            for file in ("003_timetable.sql", "002_agent_state.sql"):
                statement = ""
                for line in (
                    (ROOT / "migrations" / file)
                    .read_text(encoding="utf-8")
                    .splitlines(True)
                ):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        con.execute(statement)
                        statement = ""
        raw = SEED.read_bytes()
        seed = json.loads(raw)
        con.execute("DELETE FROM timetable")
        for room in seed["rooms"]:
            rid = room["room_id"]
            con.execute(
                """INSERT INTO rooms VALUES(?,?,?,?,?,1,?,?,?,?)
                        ON CONFLICT(room_id) DO UPDATE SET capacity=excluded.capacity,equipment=excluded.equipment,
                        requires_lab=excluded.requires_lab,socket_type=excluded.socket_type,
                        socket_count=excluded.socket_count,route_note=excluded.route_note""",
                (
                    rid,
                    rid,
                    rid[0],
                    room["capacity"],
                    json.dumps(room["equipment"]),
                    room["requires_lab"],
                    room["socket_type"],
                    room["socket_count"],
                    room["route_note"],
                ),
            )
        ids = {r["room_id"] for r in seed["rooms"]}
        for (rid,) in con.execute("SELECT room_id FROM rooms").fetchall():
            if rid not in ids:
                con.execute("DELETE FROM rooms WHERE room_id=?", (rid,))
        con.executemany(
            "INSERT INTO timetable VALUES(:room_id,:start_at,:end_at,:kind,:seats)",
            seed["events"],
        )
        rooms = {r["room_id"]: r for r in read_rooms(con)}
        for rid, first, last, purpose, seats in con.execute(
            "SELECT room_id,start_at,end_at,purpose,seats FROM bookings WHERE status='CONFIRMED'"
        ):
            room = rooms[rid]
            # Exclude this booking when checking whether the edited timetable can still honour it.
            school = [
                dict(zip(("room_id", "start_at", "end_at", "kind", "seats"), r))
                for r in con.execute(
                    "SELECT * FROM timetable WHERE room_id=? AND start_at<? AND end_at>?",
                    (rid, last, first),
                )
            ]
            all_usage = read_occupancy(con, first, last)
            if (
                room["requires_lab"]
                or remaining(room, school, first, last, purpose) < seats
                or (
                    purpose == "study"
                    and remaining(room, all_usage, first, last, purpose) < 0
                )
            ):
                raise ValueError(
                    f"Timetable changes conflict with an existing reservation: {rid} {first}"
                )
        meta = dict(
            dataset=VERSION,
            schema_version=SCHEMA_VERSION,
            base_date=seed["base_date"],
            horizon_days=str(POLICY["rules"]["horizon_days"]),
            rule_version=POLICY["version"],
            seed_sha256=hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(),
        )
        con.executemany("INSERT OR REPLACE INTO metadata VALUES(?,?)", meta.items())
        return meta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db", type=Path, default=Path(os.getenv("CAMPUS_DB") or DEFAULT_DB)
    )
    parser.add_argument("--base-date", type=date.fromisoformat)
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Apply edited timetable, preserving reservations",
    )
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        with closing(
            sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
        ) as con:
            meta = dict(con.execute("SELECT key,value FROM metadata"))
            if (
                meta.get("schema_version") != SCHEMA_VERSION
                or meta.get("seed_sha256")
                != hashlib.sha256(SEED.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                or con.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or con.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise SystemExit(
                    "Database or seed mismatch. Reimport or refresh the timetable."
                )
            print(
                "Verified",
                len(read_rooms(con)),
                "rooms,",
                con.execute("SELECT count(*) FROM timetable").fetchone()[0],
                "events",
            )
    else:
        print(
            args.db.resolve(), initialize(args.db, args.base_date, refresh=args.refresh)
        )
