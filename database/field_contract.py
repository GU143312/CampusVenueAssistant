"""Campus schema v1: authoring constraints and shared database read fields."""
from datetime import time

SCHEMA_VERSION = "campus_schema_v1"
ROOM_FIELDS = ("room_id", "room_name", "building", "capacity", "equipment", "enabled",
               "requires_lab", "distance_to_library", "noise_level")
EQUIPMENT_LABELS = {"projector": "投影", "whiteboard": "白板", "video_conference": "视频会议"}
BUILDINGS = ("B", "C")
DAILY_FIELDS = ("room_id", "start", "end", "status")
RULE_FIELDS = ("open_hour", "close_hour", "step_minutes", "min_duration", "max_duration", "horizon_days")
CLAUSE_FIELDS = ("clause_id", "title", "text", "keywords", "source")


def fields(row, expected, location):
    if not isinstance(row, dict):
        raise ValueError(f"{location}: expected an object")
    missing = sorted(set(expected) - row.keys())
    extra = sorted(row.keys() - set(expected))
    if missing or extra:
        raise ValueError(f"{location}: missing {missing}, unexpected {extra}")


def text_value(value):
    return isinstance(value, str) and bool(value.strip())


def unique_texts(values):
    return isinstance(values, list) and all(map(text_value, values)) and len(set(values)) == len(values)


def clock_minute(value, location):
    if isinstance(value, str):
        try:
            moment = time.fromisoformat(value)
            if moment.strftime("%H:%M") == value:
                return moment.hour * 60 + moment.minute
        except ValueError:
            pass
    raise ValueError(f"{location}: expected local HH:MM")


def validate_seed(rooms, bookings, policy):
    fields(policy, ("version", "simulated", "rules", "clauses"), "policies.json")
    if not text_value(policy["version"]) or policy["simulated"] is not True:
        raise ValueError("policies.json: expected a version and simulated=true")
    rules = policy["rules"]
    fields(rules, RULE_FIELDS, "rules")
    if any(type(value) is not int for value in rules.values()):
        raise ValueError("rules: expected integer values")
    # Both framework validators implement this v1 policy grid.
    if tuple(rules[k] for k in RULE_FIELDS) != (8, 22, 30, 30, 120, 7):
        raise ValueError("rules: changed policy grid requires a coordinated application update")
    if not isinstance(policy["clauses"], list):
        raise ValueError("clauses: expected a list")
    ids = set()
    for i, clause in enumerate(policy["clauses"]):
        label = f"clauses[{i}]"
        fields(clause, CLAUSE_FIELDS, label)
        if not all(text_value(clause[k]) for k in ("clause_id", "title", "text", "source")):
            raise ValueError(f"{label}: expected non-empty text")
        if clause["clause_id"] in ids or not unique_texts(clause["keywords"]):
            raise ValueError(f"{label}: duplicate identifier or invalid keywords")
        ids.add(clause["clause_id"])

    if not isinstance(rooms, list) or not isinstance(bookings, list):
        raise ValueError("rooms.json and daily_bookings.json must contain arrays")
    ids = set()
    for i, room in enumerate(rooms):
        label = f"rooms[{i}]"
        fields(room, ROOM_FIELDS, label)
        if not text_value(room["room_id"]) or room["room_id"] in ids or not text_value(room["room_name"]):
            raise ValueError(f"{label}: expected unique room_id and non-empty room_name")
        ids.add(room["room_id"])
        if room["building"] not in BUILDINGS:
            raise ValueError(f"{label}.building: expected one of {BUILDINGS}")
        for key, minimum in (("capacity", 1), ("distance_to_library", 0), ("noise_level", 1)):
            if type(room[key]) is not int or room[key] < minimum:
                raise ValueError(f"{label}.{key}: expected an integer >= {minimum}")
        if room["noise_level"] > 5:
            raise ValueError(f"{label}.noise_level: expected 1–5")
        if not unique_texts(room["equipment"]) or set(room["equipment"]) - EQUIPMENT_LABELS.keys():
            raise ValueError(f"{label}.equipment: expected a list of distinct equipment codes")
        for key in ("enabled", "requires_lab"):
            if type(room[key]) is not bool:
                raise ValueError(f"{label}.{key}: expected true or false")

    for i, booking in enumerate(bookings):
        label = f"daily_bookings[{i}]"
        fields(booking, DAILY_FIELDS, label)
        if not text_value(booking["room_id"]) or booking["room_id"] not in ids:
            raise ValueError(f"{label}.room_id: unknown room")
        start = clock_minute(booking["start"], f"{label}.start")
        end = clock_minute(booking["end"], f"{label}.end")
        if start >= end or booking["status"] not in ("CONFIRMED", "CANCELLED"):
            raise ValueError(f"{label}: expected start < end and a canonical booking status")
