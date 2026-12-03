"""Public room-day view shared by both interfaces; never returns booking owners."""
from datetime import date, datetime, time, timedelta

from booking_rules import read_occupancy


def room_schedule(con, room_id, date_local, now):
    from campus_dataset import POLICY
    day = date.fromisoformat(date_local)
    meta = dict(con.execute("SELECT key,value FROM metadata"))
    if meta["rule_version"] != POLICY["version"]:
        return "RULE_MISMATCH", None
    if not now.date() <= day < now.date() + timedelta(days=POLICY["rules"]["horizon_days"]):
        return "INVALID_ARGUMENT", None
    base = date.fromisoformat(meta["base_date"])
    if not base <= day < base + timedelta(days=int(meta["horizon_days"])):
        return "DATA_OUT_OF_RANGE", None
    room = con.execute("SELECT enabled,requires_lab FROM rooms WHERE room_id=?", (room_id,)).fetchone()
    if room is None:
        return "NOT_FOUND", None
    if not room[0] or room[1]:
        return "FORBIDDEN", None
    midnight = datetime.combine(day, time.min)
    events = read_occupancy(con, midnight.isoformat(), (midnight + timedelta(days=1)).isoformat())
    return "OK", {"room_id": room_id, "date_local": day.isoformat(), "opening": ["08:00", "22:00"],
        "busy": [{"kind": r["kind"], "seats": r["seats"], "start_local": r["start_at"] + "+08:00",
                  "end_local": r["end_at"] + "+08:00"} for r in events if r["room_id"] == room_id],
        "notice": "未列出的时段仍需按人数、用途、设备查询余位；自习占用不等于整间不可用。"}
