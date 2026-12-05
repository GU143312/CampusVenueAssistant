"""Shared occupancy, transfer estimates and all-or-nothing reservation writes."""

import json
import sqlite3
import uuid
from contextlib import nullcontext
from collections import Counter
from datetime import datetime, time, timedelta
from math import ceil


class BookingConflictError(ValueError):
    pass


def read_occupancy(con, start_at, end_at):
    sql = """SELECT room_id,start_at,end_at,kind,seats FROM timetable
             WHERE start_at < ? AND end_at > ?
             UNION ALL
             SELECT room_id,start_at,end_at,purpose,CASE WHEN purpose='study' THEN seats END
             FROM bookings WHERE status='CONFIRMED' AND start_at < ? AND end_at > ?
             ORDER BY room_id,start_at"""
    rows = con.execute(sql, (end_at, start_at, end_at, start_at))
    return [
        dict(zip(("room_id", "start_at", "end_at", "kind", "seats"), row))
        for row in rows
    ]


def remaining(room, events, start, end, purpose):
    """Minimum simultaneous free seats throughout [start, end). NULL seats blocks the room."""
    changes = Counter()
    for row in events:
        if (
            row["room_id"] != room["room_id"]
            or row["start_at"] >= end
            or row["end_at"] <= start
        ):
            continue
        if row["seats"] is None or purpose == "discussion":
            return 0
        changes[max(row["start_at"], start)] += row["seats"]
        changes[min(row["end_at"], end)] -= row["seats"]
    used = peak = 0
    for moment in sorted(changes):
        used += changes[moment]
        peak = max(peak, used)
    return room["capacity"] - peak


def journey(source, dest, departure, lift_only=False):
    """Origins are room codes, building entrances, or LIB1..LIB3. Values are demo estimates."""
    import re

    def point(code):
        if code in ("LIB1", "LIB2", "LIB3"):
            return "N", int(code[-1]), True
        if not re.fullmatch(r"[BCON](?:[1-8](?:[0-9]{2})?)?", code):
            raise ValueError("Use a B/C/O/N building, room code or LIB1–LIB3")
        return code[0], int(code[1]) if len(code) > 1 else 1, False

    a, af, library = point(source)
    b, bf, dest_library = point(dest)
    minute = departure.hour * 60 + departure.minute
    peak = any(t - 15 <= minute <= t for t in (530, 540, 750, 930, 1140)) or any(
        t <= minute <= t + 15 for t in (700, 710, 920, 1100, 1310)
    )

    def vertical(block, low, high):
        if low == high:
            return 0
        stairs = sum(
            25 if block in "BC" or f <= 3 else 40 for f in range(low + 1, high + 1)
        )
        wait = {"O": 300 if peak else 180, "N": 330 if peak else 120}.get(
            block, 240 if peak else 60
        )
        lift = wait + 5 * (high - low)
        return lift if lift_only else min(stairs, lift)

    if a == b and library == dest_library:
        seconds = vertical(a, min(af, bf), max(af, bf))
    else:
        ground = 80 if a == b else (120 if "N" in (a, b) and "O" not in (a, b) else 60)
        seconds = vertical(a, 1, af) + ground + vertical(b, 1, bf)
    return ceil(seconds / 60)


def transfer_minutes(source, dest, departure, lift_only=False):
    travel = journey(source, dest, departure, lift_only)
    return max(15, 15 * ceil((travel + 2) / 15))


def reserve(
    path,
    user_id,
    legs,
    purpose,
    seats,
    request_id,
    now,
    *,
    equipment=(),
    connection=None,
    lift_only=False,
    socket_type=None,
    socket_min_count=None,
):
    """Revalidate every leg under one SQLite writer lock. Replay by immutable request key."""
    from campus_dataset import POLICY

    if (
        purpose not in ("study", "discussion")
        or type(seats) is not int
        or seats < 1
        or not legs
        or not user_id
        or not request_id
    ):
        raise ValueError("Invalid reservation")
    rules = POLICY["rules"]
    con = connection or sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with (con if connection is None else nullcontext()):
            if connection is None:
                con.execute("PRAGMA foreign_keys=ON")
                con.execute("BEGIN IMMEDIATE")
            old = [
                dict(row)
                for row in con.execute(
                    "SELECT * FROM bookings WHERE plan_id=? ORDER BY start_at",
                    (request_id,),
                )
            ]
            expected = [
                (l["room_id"], l["start_at"], l["end_at"], user_id, purpose, seats)
                for l in legs
            ]
            if old:
                if [
                    tuple(
                        r[k]
                        for k in (
                            "room_id",
                            "start_at",
                            "end_at",
                            "user_id",
                            "purpose",
                            "seats",
                        )
                    )
                    for r in old
                ] != expected:
                    raise ValueError("Request key already used for another reservation")
                return old, True
            meta = dict(con.execute("SELECT key,value FROM metadata"))
            base = datetime.fromisoformat(meta["base_date"]).date()
            previous = None
            ids = []
            for i, leg in enumerate(legs):
                rid = leg["room_id"]
                start, end = (
                    datetime.fromisoformat(leg[k]) for k in ("start_at", "end_at")
                )
                if (
                    start.tzinfo
                    or end.tzinfo
                    or start.date() != end.date()
                    or start <= now.replace(tzinfo=None)
                    or not base
                    <= start.date()
                    < base + timedelta(days=int(meta["horizon_days"]))
                    or start.time() < time(rules["open_hour"])
                    or end.time() > time(rules["close_hour"])
                    or any(
                        t.second or t.microsecond or t.minute % rules["step_minutes"]
                        for t in (start, end)
                    )
                    or not rules["min_duration"] * 60
                    <= (end - start).total_seconds()
                    <= rules["max_duration"] * 60
                ):
                    raise ValueError(
                        "Reservation outside the demo date, time or duration rules"
                    )
                if previous:
                    last_room, last_end = previous
                    if (
                        start.date() != last_end.date()
                        or rid == last_room
                        or start
                        < last_end
                        + timedelta(minutes=transfer_minutes(last_room, rid, last_end, lift_only))
                    ):
                        raise ValueError("Insufficient transfer time between rooms")
                previous = rid, end
                room = con.execute(
                    "SELECT * FROM rooms WHERE room_id=? AND enabled=1 AND requires_lab=0",
                    (rid,),
                ).fetchone()
                if not room or not set(equipment) <= set(json.loads(room["equipment"])):
                    raise BookingConflictError("场地或设备条件已变化，请重新查询")
                if socket_type and room["socket_type"] != socket_type:
                    raise BookingConflictError("场地插座类型不能证明满足当前硬性要求，请重新查询")
                if socket_min_count is not None:
                    raw_count = str(room["socket_count"])
                    if not raw_count.isdigit() or int(raw_count) < socket_min_count:
                        raise BookingConflictError("场地插座数量不能证明满足当前硬性要求，请重新查询")
                first, last = start.isoformat(), end.isoformat()
                events = read_occupancy(con, first, last)
                if remaining(room, events, first, last, purpose) < seats:
                    raise BookingConflictError("该时段余位不足或已被占用")
                bid = "BK-" + uuid.uuid4().hex[:12].upper()
                con.execute(
                    """INSERT INTO bookings(booking_id,user_id,room_id,start_at,end_at,idempotency_key,
                            created_at,purpose,seats,plan_id) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        bid,
                        user_id,
                        rid,
                        first,
                        last,
                        f"{request_id}/{i}",
                        now.isoformat(),
                        purpose,
                        seats,
                        request_id,
                    ),
                )
                ids.append(bid)
            return [
                dict(
                    con.execute(
                        "SELECT * FROM bookings WHERE booking_id=?", (bid,)
                    ).fetchone()
                )
                for bid in ids
            ], False
    finally:
        if connection is None:
            con.close()


def cancel_plan(con, booking_id, user_id):
    """Cancel every leg of the selected owned plan; caller owns the write transaction."""
    row = con.execute("SELECT * FROM bookings WHERE booking_id=? AND user_id=?",
                      (booking_id, user_id)).fetchone()
    if row is None:
        raise PermissionError("没有找到属于当前用户的该预约")
    con.execute("UPDATE bookings SET status='CANCELLED' WHERE plan_id=? AND user_id=?",
                (row["plan_id"], user_id))
    return [dict(r) for r in con.execute(
        "SELECT * FROM bookings WHERE plan_id=? AND user_id=? ORDER BY start_at",
        (row["plan_id"], user_id))]
