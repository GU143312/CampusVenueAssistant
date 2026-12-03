import asyncio
import sqlite3
import json
from concurrent.futures import ThreadPoolExecutor

from app.mcp_client import call_tool, server_connection
from domain.booking_service import BookingService
from storage.repository import campus_dataset

QUERY = dict(date_local="2026-12-07", earliest_start="18:30", latest_end="19:00",
             duration_minutes=30, participants=2, required_equipment=[], room_id="B101", purpose="study")


def prepared(service, user="student", session="session"):
    result = service.prepare_booking(QUERY, session, user)
    assert result["ok"], result
    data = result["data"]
    return data["pending_action"]["action_id"], data["candidates"][0]["candidate_id"]


def test_confirm_cancel_restart_and_replay(db):
    service = BookingService(db)
    action, candidate = prepared(service)
    assert service.list_bookings("student")["data"]["bookings"] == []
    receipt = service.confirm(action, "session", "student", candidate)
    assert receipt["ok"]
    assert BookingService(db).confirm(action, "session", "student", candidate)["data"]["replayed"]
    bid = receipt["data"]["bookings"][0]["booking_id"]
    cancel = service.prepare_cancel(bid, "session", "student")["data"]["pending_action"]
    assert len(service.list_bookings("student")["data"]["bookings"]) == 1
    assert service.confirm(cancel["action_id"], "session", "student")["ok"]
    assert service.confirm(cancel["action_id"], "session", "student")["data"]["replayed"]
    assert service.list_bookings("student")["data"]["bookings"] == []
    assert service.confirm(action, "session", "student", candidate)["data"]["bookings"][0]["status"] == "CANCELLED"


def test_expiry_ownership_supersession_and_tamper(db):
    tick = [100.0]
    service = BookingService(db, clock=lambda: tick[0])
    action, candidate = prepared(service)
    assert service.confirm(action, "other", "student", candidate)["code"] == "FORBIDDEN"
    assert service.confirm(action, "session", "other", candidate)["code"] == "FORBIDDEN"
    assert service.confirm(action, "session", "student", "invented")["code"] == "INVALID_ACTION"
    tick[0] += 1200
    assert service.confirm(action, "session", "student", candidate)["code"] == "EXPIRED"
    action, candidate = prepared(service)
    service.prepare_booking({**QUERY, "participants": 0}, "session", "student")
    assert service.confirm(action, "session", "student", candidate)["code"] == "INVALID_ACTION"
    assert service.list_bookings("student")["data"]["bookings"] == []


def test_conflict_requeries_requires_fresh_confirmation(db):
    service = BookingService(db)
    action, candidate = prepared(service)
    other = service.prepare_booking({**QUERY, "participants": 6}, "rival-session", "rival")["data"]
    assert service.confirm(other["pending_action"]["action_id"], "rival-session", "rival",
                           other["candidates"][0]["candidate_id"])["ok"]
    result = service.confirm(action, "session", "student", candidate)
    assert result["code"] == "CONFLICT"
    assert result["data"]["recovery"]["ok"]
    assert not result["data"]["recovery"]["data"]["candidates"]
    assert not service.list_bookings("student")["data"]["bookings"]
    assert service.confirm(action, "session", "student", candidate)["code"] == "INVALID_ACTION"


def test_conflict_replacement_is_not_automatically_booked(db):
    service = BookingService(db)
    request = {**QUERY, "room_id": None, "purpose": "discussion", "latest_end": "20:00"}
    data = service.prepare_booking(request, "session", "student")["data"]
    candidate = data["candidates"][0]
    action = data["pending_action"]["action_id"]
    campus_dataset.reserve(db, "rival", candidate["legs"], "discussion", 2, "rival-key", campus_dataset.scenario_now())
    recovery = service.confirm(action, "session", "student", candidate["candidate_id"])["data"]["recovery"]["data"]
    assert recovery["candidates"] and recovery["pending_action"]["action_id"] != action
    assert service.list_bookings("student")["data"]["bookings"] == []
    assert service.confirm(recovery["pending_action"]["action_id"], "session", "student",
                           recovery["candidates"][0]["candidate_id"])["ok"]


def test_concurrent_confirmation_is_one_write(db):
    service = BookingService(db)
    action, candidate = prepared(service)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: BookingService(db).confirm(action, "session", "student", candidate), range(2)))
    assert all(r["ok"] for r in results)
    assert sum(r["data"]["replayed"] for r in results) == 1
    assert len(service.list_bookings("student")["data"]["bookings"]) == 1


def test_cancel_other_user_does_not_change_rows(db):
    service = BookingService(db)
    action, candidate = prepared(service)
    bid = service.confirm(action, "session", "student", candidate)["data"]["bookings"][0]["booking_id"]
    assert service.prepare_cancel(bid, "other-session", "other")["code"] == "FORBIDDEN"
    assert len(service.list_bookings("student")["data"]["bookings"]) == 1


def test_later_leg_failure_rolls_back_first_leg(db):
    service = BookingService(db)
    action, candidate = prepared(service)
    with sqlite3.connect(db) as con:
        payload = json.loads(con.execute("SELECT payload FROM sdk_actions WHERE action_id=?", (action,)).fetchone()[0])
        payload["candidates"][0]["legs"].append(dict(room_id="UNKNOWN", start_at="2026-12-07T19:30:00", end_at="2026-12-07T20:00:00"))
        con.execute("UPDATE sdk_actions SET payload=? WHERE action_id=?", (json.dumps(payload), action))
    assert service.confirm(action, "session", "student", candidate)["code"] == "CONFLICT"
    assert not service.list_bookings("student")["data"]["bookings"]


def test_cancel_plan_preview_includes_every_leg(db):
    legs = [dict(room_id="B101", start_at="2026-12-07T18:30:00", end_at="2026-12-07T19:00:00"),
            dict(room_id="C406", start_at="2026-12-07T19:30:00", end_at="2026-12-07T20:00:00")]
    # Isolate a valid split plan from timetable generation details.
    with sqlite3.connect(db) as con:
        con.execute("DELETE FROM timetable WHERE room_id='C406' AND start_at<'2026-12-07T20:00:00' AND end_at>'2026-12-07T19:30:00'")
    rows, _ = campus_dataset.reserve(db, "student", legs, "study", 1, "split-test", campus_dataset.scenario_now())
    service = BookingService(db)
    preview = service.prepare_cancel(rows[1]["booking_id"], "session", "student")["data"]
    assert len(preview["bookings"]) == 2
    result = service.confirm(preview["pending_action"]["action_id"], "session", "student")
    assert [r["status"] for r in result["data"]["bookings"]] == ["CANCELLED", "CANCELLED"]


def test_real_mcp_confirmation_and_private_tool_boundary(db, monkeypatch):
    monkeypatch.setenv("CAMPUS_DB", str(db))
    async def flow():
        async with server_connection() as server:
            names = {t.name for t in await server.list_tools()}
            assert not {"prepare_booking", "confirm_booking", "prepare_cancel", "list_user_bookings"} & names
        data = (await call_tool("prepare_booking", dict(request=QUERY, session_id="session", user_id="student")))["data"]
        identity = dict(session_id="session", user_id="student")
        result = await call_tool("confirm_booking", dict(**identity, action_id=data["pending_action"]["action_id"], candidate_id=data["candidates"][0]["candidate_id"]))
        assert result["ok"]
        cancel = await call_tool("prepare_cancel", dict(**identity, booking_id=result["data"]["bookings"][0]["booking_id"]))
        assert (await call_tool("confirm_booking", dict(**identity, action_id=cancel["data"]["pending_action"]["action_id"])))["ok"]
    asyncio.run(flow())


def test_form_booking_cancel_callbacks_and_explicit_purpose(db, monkeypatch):
    from app.ui import search_form, confirm_form, prepare_cancel_form, confirm_cancel_form, refresh_bookings
    monkeypatch.setenv("CAMPUS_DB", str(db))
    args = ["2026-12-07", "18:30", "19:00", 30, 2, [], "不限", "无偏好", "study", "B101", "", False, True]
    async def flow():
        invalid = list(args)
        invalid[8] = None
        assert (await search_form("session", "student", *invalid))[4]["code"] == "INVALID_ARGUMENT"
        search = await search_form("session", "student", *args)
        state = search[4]
        candidate = state["data"]["candidates"][0]["candidate_id"]
        confirmed = await confirm_form(state, candidate, "student", "session")
        assert "CONFIRMED" in confirmed[0]
        rows, _, _ = await refresh_bookings("student")
        preview = await prepare_cancel_form(rows[0]["booking_id"], "session", "student")
        assert "尚未执行" in preview[0]
        assert "已取消" in await confirm_cancel_form(preview[2], "session", "student")
        assert (await refresh_bookings("student"))[0] == []
    asyncio.run(flow())


def test_form_transport_failure_is_not_empty_availability(monkeypatch):
    from app import ui
    async def fail(*args, **kwargs):
        raise TimeoutError()
    monkeypatch.setattr(ui, "call_tool", fail)
    result = asyncio.run(ui.safe_tool("confirm_booking", {}))
    assert result["code"] == "TOOL_UNAVAILABLE" and "未知" in result["error"]["message"]
    assert "连接中断" in asyncio.run(ui.refresh_bookings("student"))[2]
