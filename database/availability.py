"""Offer full, split and shorter plans from one consistent read of the shared timetable."""

from collections import Counter
from datetime import datetime, timedelta, time

from booking_rules import remaining, transfer_minutes, journey
from campus_dataset import POLICY, read_rooms, read_occupancy

STEP = timedelta(minutes=POLICY["rules"]["step_minutes"])
MINIMUM = timedelta(minutes=POLICY["rules"]["min_duration"])


def search(
    con,
    *,
    first,
    last,
    minutes,
    people,
    purpose,
    now,
    equipment=(),
    building=None,
    room_id=None,
    flexible=True,
    origin=None,
    lift_only=False,
    room_filter=None,
    duration_mode="window",
    allow_split=True,
    candidate_filter=None,
):
    """Times are local naive datetimes. Return alternatives only if no single room fits."""
    rules = POLICY["rules"]
    meta = dict(con.execute("SELECT key,value FROM metadata"))
    base = datetime.fromisoformat(meta["base_date"]).date()
    if (
        not base <= first.date() < base + timedelta(days=int(meta["horizon_days"]))
        or first.date() != last.date()
        or first.date() < now.date()
        or first >= last
        or first.time() < time(rules["open_hour"])
        or last.time() > time(rules["close_hour"])
        or any(
            t.tzinfo or t.minute % rules["step_minutes"] or t.second or t.microsecond
            for t in (first, last)
        )
        or not rules["min_duration"] <= minutes <= rules["max_duration"]
        or minutes % rules["step_minutes"]
        or people < 1
        or purpose not in ("study", "discussion")
    ):
        raise ValueError("Invalid booking date, window, duration or purpose")
    period = timedelta(minutes=minutes)
    room_list = read_rooms(con)
    busy = read_occupancy(con, first.isoformat(), last.isoformat())
    rejected = Counter()
    full, windows = [], []
    eligible = 0

    def leg(room, start, end):
        left = remaining(room, busy, start.isoformat(), end.isoformat(), purpose)
        travel = journey(origin, room["room_id"], start, lift_only) if origin else None
        return {
            **room,
            "travel_minutes": travel,
            "room_id": room["room_id"],
            "start_at": start.isoformat(),
            "end_at": end.isoformat(),
            "remaining_seats": left,
        }

    def offer(legs, kind):
        net = sum(
            (
                datetime.fromisoformat(l["end_at"])
                - datetime.fromisoformat(l["start_at"])
            ).seconds
            // 60
            for l in legs
        )
        return {
            **legs[0],
            "end_at": legs[-1]["end_at"],
            "legs": legs,
            "match_type": kind,
            "usable_minutes": net,
            "remaining_seats": min(l["remaining_seats"] for l in legs),
        }

    for room in room_list:
        reason = (
            "disabled"
            if not room["enabled"]
            else "qualification"
            if room["requires_lab"]
            else "capacity"
            if room["capacity"] < people
            else "equipment"
            if not set(equipment) <= set(room["equipment"])
            else "building"
            if building and room["building"] != building
            else "room"
            if room_id and room_id != room["room_id"]
            else "additional_requirements"
            if room_filter is not None and not room_filter(room)
            else None
        )
        if reason:
            rejected[reason] += 1
            continue
        eligible += 1
        cursor, start = first, None
        while cursor <= last:
            fits = (
                cursor < last
                and cursor > now
                and remaining(
                    room, busy, cursor.isoformat(), (cursor + STEP).isoformat(), purpose
                )
                >= people
            )
            if fits and start is None:
                start = cursor
            if not fits and start is not None:
                if cursor - start >= MINIMUM:
                    windows.append((room, start, cursor))
                    t = start
                    while t + period <= cursor:
                        if flexible or t == first:
                            candidate = offer([leg(room, t, t + period)], "full")
                            if candidate_filter is None or candidate_filter(candidate):
                                full.append(candidate)
                        t += STEP
                start = None
            cursor += STEP
    if full:
        return full, dict(rejected)
    # Keep alternatives in the requested time window and explicitly show the lost minutes.
    options = []
    for room, start, end in windows:
        if not flexible and start != first:
            continue
        options.append(offer([leg(room, start, min(end, start + period))], "partial"))
        if not allow_split:
            continue
        for other, second_start, second_end in windows:
            if (
                other["room_id"] == room["room_id"]
                or second_end <= end
                or second_start >= (last if duration_mode == "net" else start + period)
            ):
                continue
            first_end = min(end, start + period - MINIMUM - (timedelta(0) if duration_mode == "net" else STEP))
            while first_end >= start + MINIMUM:
                move = timedelta(
                    minutes=transfer_minutes(
                        room["room_id"], other["room_id"], first_end, lift_only
                    )
                )
                resume = max(first_end + move, second_start)
                finish = min(second_end, last, resume + period - (first_end-start)) if duration_mode == "net" else min(second_end, start + period)
                if finish - resume >= MINIMUM:
                    options.append(
                        offer(
                            [leg(room, start, first_end), leg(other, resume, finish)],
                            "split",
                        )
                    )
                    break
                first_end -= STEP
    options.sort(
        key=lambda o: (
            -o["usable_minutes"],
            len(o["legs"]),
            o["start_at"],
            o["room_id"],
        )
    )
    if not options:
        rejected["no_free_slot"] = eligible
    return options, dict(rejected)
