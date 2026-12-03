from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import sqlite3

import pytest

from storage.repository import campus_dataset
from booking_rules import BookingConflictError, remaining, journey


def leg(room, start, end, day="2026-12-07"):
    return dict(room_id=room, start_at=f"{day}T{start}:00", end_at=f"{day}T{end}:00")


def test_concurrent_last_seats_and_refresh(db):
    legs = [leg("B101", "18:30", "19:00")]

    def book(i):
        try:
            campus_dataset.reserve(
                db, "u", legs, "study", 4, str(i), campus_dataset.scenario_now()
            )
            return True
        except BookingConflictError:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(book, [1, 2])) == [False, True]
    campus_dataset.initialize(db, refresh=True)
    with closing(sqlite3.connect(db)) as con:
        data = campus_dataset.read_occupancy(
            con, legs[0]["start_at"], legs[0]["end_at"]
        )
        assert (
            remaining(
                {"room_id": "B101", "capacity": 10},
                data,
                legs[0]["start_at"],
                legs[0]["end_at"],
                "study",
            )
            == 3
        )


def test_peak_not_sum_and_half_open_endpoints():
    first = leg("B101", "13:00", "13:30")
    second = leg("B101", "13:30", "14:00")
    events = [dict(first, seats=4), dict(second, seats=6)]
    assert (
        remaining(
            {"room_id": "B101", "capacity": 10},
            events,
            first["start_at"],
            second["end_at"],
            "study",
        )
        == 4
    )


def test_split_rechecks_second_leg_and_rolls_back(db, service, request_data):
    def query(day):
        return service.search(
            dict(
                request_data,
                date_local=day,
                participants=18,
                earliest_start="14:00",
                latest_end="16:00",
                duration_minutes=120,
            )
        )["data"]["candidates"][0]

    plan = query("2026-12-09")
    assert (plan["match_type"], plan["usable_minutes"]) == ("split", 105)
    assert [
        (l["room_id"], l["start_at"][11:16], l["end_at"][11:16]) for l in plan["legs"]
    ] == [("N211", "14:00", "14:45"), ("N316", "15:00", "16:00")]
    partial = query("2026-12-17")
    assert (partial["match_type"], partial["usable_minutes"]) == ("partial", 75)
    campus_dataset.reserve(
        db, "other", [plan["legs"][1]], "discussion", 5, "other", service.now
    )
    with pytest.raises(BookingConflictError):
        campus_dataset.reserve(
            db, "user", plan["legs"], "discussion", 18, "split", service.now
        )
    with closing(sqlite3.connect(db)) as con:
        assert (
            con.execute(
                "SELECT count(*) FROM bookings WHERE plan_id='split'"
            ).fetchone()[0]
            == 0
        )


def test_library_wings():
    assert journey("LIB3", "N316", datetime(2026, 12, 7, 14)) == 3


def test_conflicting_refresh_preserves_timetable_and_bookings(
    db, monkeypatch, tmp_path
):
    import json

    window = leg("B101", "18:30", "19:00")
    campus_dataset.reserve(
        db, "pair", [window], "study", 2, "pair", campus_dataset.scenario_now()
    )
    payload = json.loads(campus_dataset.SEED.read_bytes())
    next(
        e
        for e in payload["events"]
        if e["room_id"] == "B101" and e["kind"] == "Shared study"
    )["seats"] = 9
    changed = tmp_path / "new-seed.json"
    changed.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(campus_dataset, "SEED", changed)
    with pytest.raises(ValueError, match="existing reservation"):
        campus_dataset.initialize(db, refresh=True)
    with closing(sqlite3.connect(db)) as con:
        occupied = campus_dataset.read_occupancy(
            con, window["start_at"], window["end_at"]
        )
        assert (
            remaining(
                {"capacity": 10, "room_id": "B101"},
                occupied,
                window["start_at"],
                window["end_at"],
                "study",
            )
            == 5
        )
