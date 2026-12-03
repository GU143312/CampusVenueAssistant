"""Compile the editable English workbook into the dependency-free demo seed."""

import argparse
import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent
FIRST_DAY = date(2026, 12, 7)
EVENTS = {
    "Meeting",
    "School event",
    "Maintenance",
    "Closure",
    "Cleaning",
    "Shared study",
}


def records(sheet, headers):
    rows = iter(
        sheet.iter_rows(
            min_row=7, min_col=2, max_col=len(headers) + 1, values_only=True
        )
    )
    if tuple(headers) != next(rows):
        raise ValueError(f"{sheet.title}: expected headers {headers}")
    for row in rows:
        if any(value is not None for value in row):
            yield row


def clock(value):
    if isinstance(value, str):
        value = time.fromisoformat(value)
    if not isinstance(value, time) or value.second or value.microsecond or value.tzinfo:
        raise ValueError(f"Expected a local time in whole minutes, got {value!r}")
    return value


def lesson_start(day, start):
    if isinstance(day, datetime):
        day = day.date()
    if not isinstance(day, date) or not FIRST_DAY <= day < FIRST_DAY + timedelta(
        days=14
    ):
        raise ValueError(
            f"Class change requires a date in the two teaching weeks: {day!r}"
        )
    return datetime.combine(day, clock(start))


def apply_class_changes(sheet, classes, rooms):
    """Resolve all sources against the original grid so even a room swap is order independent."""
    originals = {(e["room_id"], e["start_at"]): e for e in classes}
    if len(originals) != len(classes):
        raise ValueError("Duplicate class in weekly timetable")
    moved = set()
    for day, rid, start, new_day, new_room, new_start in records(
        sheet,
        [
            "Original date",
            "Original room",
            "Original start",
            "New date",
            "New room",
            "New start",
        ],
    ):
        key = rid, lesson_start(day, start).isoformat()
        if key not in originals or key in moved:
            raise ValueError(f"Missing or already moved weekly class: {key}")
        replacement = lesson_start(new_day, new_start)
        finish = replacement + timedelta(minutes=170)
        if (
            new_room not in rooms
            or replacement.time() < time(8)
            or finish.date() != replacement.date()
            or finish.time() > time(22)
            or (new_room, replacement.isoformat()) == key
        ):
            raise ValueError(f"Invalid class change for {key}")
        originals[key].update(
            room_id=new_room,
            start_at=replacement.isoformat(),
            end_at=finish.isoformat(),
        )
        moved.add(key)


def compile_seed(path):
    wb = load_workbook(path, read_only=True, data_only=False)
    rooms, events = {}, []
    try:
        for rid, cap, plug, qty, access, projector, board, note in records(
            wb["Rooms"],
            [
                "Room",
                "Capacity",
                "Socket type",
                "Socket count",
                "Access",
                "Projector",
                "Whiteboard",
                "Route note",
            ],
        ):
            if (
                not isinstance(rid, str)
                or not re.fullmatch(r"[BCON][1-8][0-9]{2}", rid)
                or rid in rooms
                or type(cap) is not int
                or cap < 1
                or access not in ("Standard", "Lab approval")
                or projector not in ("Yes", "No")
                or board not in ("Yes", "No")
                or plug not in ("HK", "New CN", "None", "Mixed")
                or qty is None
            ):
                raise ValueError(f"Invalid room information for {rid}")
            rooms[rid] = dict(
                room_id=rid,
                capacity=cap,
                socket_type=plug,
                socket_count=str(qty),
                requires_lab=access == "Lab approval",
                route_note=note or "",
                equipment=[
                    k
                    for k, v in (("projector", projector), ("whiteboard", board))
                    if v == "Yes"
                ],
            )

        def add(day, rid, start, end, kind, seats=None):
            start, end = clock(start), clock(end)
            if (
                rid not in rooms
                or not FIRST_DAY <= day < FIRST_DAY + timedelta(days=14)
                or not time(8) <= start < end <= time(22)
            ):
                raise ValueError(f"Invalid event {day} {rid} {start}–{end}")
            if kind == "Shared study":
                if type(seats) is not int or not 1 <= seats <= rooms[rid]["capacity"]:
                    raise ValueError(f"Invalid seat count in {rid}")
            elif seats is not None:
                raise ValueError(f"Only shared study takes seats: {rid}")
            events.append(
                dict(
                    room_id=rid,
                    start_at=datetime.combine(day, start).isoformat(),
                    end_at=datetime.combine(day, end).isoformat(),
                    kind=kind,
                    seats=seats,
                )
            )

        for rid, start, end, *days in records(
            wb["Weekly classes"],
            ["Room", "From", "Until", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        ):
            for weekday, mark in enumerate(days):
                if mark is None:
                    continue
                if mark != "Class" or datetime.combine(
                    FIRST_DAY, clock(end)
                ) - datetime.combine(FIRST_DAY, clock(start)) != timedelta(minutes=170):
                    raise ValueError(f"Expected a 170-minute Class in {rid}")
                for offset in (weekday, weekday + 7):
                    add(FIRST_DAY + timedelta(days=offset), rid, start, end, "Class")
        if "Class changes" in wb.sheetnames:
            apply_class_changes(wb["Class changes"], events, rooms)
        for day, rid, start, end, kind, seats in records(
            wb["Dated events"], ["Date", "Room", "From", "Until", "Event", "Seats used"]
        ):
            if kind not in EVENTS:
                raise ValueError(f"Unknown event {kind}")
            add(
                day.date() if isinstance(day, datetime) else day,
                rid,
                start,
                end,
                kind,
                seats,
            )
    finally:
        wb.close()
    if not rooms or not events:
        raise ValueError("Missing timetable data")
    events.sort(key=lambda e: (e["room_id"], e["start_at"], e["end_at"]))
    for rid, room in rooms.items():
        changes = {}
        for e in events:
            if e["room_id"] == rid:
                n = e["seats"] or room["capacity"]
                for moment, delta in ((e["start_at"], n), (e["end_at"], -n)):
                    changes[moment] = changes.get(moment, 0) + delta
        used = 0
        for moment in sorted(changes):
            used += changes[moment]
            if used > room["capacity"]:
                raise ValueError(f"Timetable conflict: {rid} at {moment}")
    return dict(
        base_date=FIRST_DAY.isoformat(), rooms=list(rooms.values()), events=events
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "workbook", nargs="?", type=Path, default=ROOT / "seed/Campus Timetable.xlsx"
    )
    args = parser.parse_args()
    seed = compile_seed(args.workbook)
    target = ROOT / "seed/timetable.json"
    from tempfile import NamedTemporaryFile

    with NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=target.parent, delete=False
    ) as tmp:
        tmp.write('{\n  "base_date": ' + json.dumps(seed["base_date"]) + ",\n")
        for name in ("rooms", "events"):
            tmp.write(f'  "{name}": [\n    ')
            tmp.write(
                ",\n    ".join(
                    json.dumps(row, ensure_ascii=False) for row in seed[name]
                )
            )
            tmp.write("\n  ]" + ("," if name == "rooms" else "") + "\n")
        tmp.write("}\n")
    Path(tmp.name).replace(target)
    print(f"{len(seed['rooms'])} rooms, {len(seed['events'])} events")
