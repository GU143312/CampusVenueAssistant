"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.
State, explicit approval, durable idempotency and real transaction races.
"""
import asyncio
import sqlite3
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from agent_layer.dialogue import Interpretation, RequirementValues
from app.booking_controller import BookingController
from app.mcp_client import decode_result, server_connection
from domain.booking_service import BookingError, BookingService
from domain.query_service import QueryService, TZ


@pytest.fixture
def booking(db):
    service = BookingService(db, datetime(2026, 10, 20, 9, tzinfo=TZ))
    service.initialize()
    return service


def prepared(service, req, sid=None):
    sid = sid or service.new_session()
    state = service.begin_turn(sid, "Find rooms")
    service.update_requirements(sid, state["version"], {k: v for k, v in req.items() if k != "limit"})
    options = QueryService(service.path, service.now).search(req)["data"]["candidates"]
    service.publish_candidates(sid, state["version"], options)
    p = service.prepare(sid, state["version"], "create", options[0]["candidate_id"])
    return sid, p


def commit(service, sid, p):
    return service.execute(sid, p["token"], p["token"], p["kind"])


def test_requires_real_approval_and_rejects_old_version(booking, request_data):
    sid, p = prepared(booking, request_data)
    assert commit(booking, sid, p)["code"] == "CONFIRMATION_REQUIRED"
    booking.approve(sid, p["token"])
    state = booking.begin_turn(sid, "Change to 12 people")
    booking.update_requirements(sid, state["version"], {"participants": 12})
    assert commit(booking, sid, p)["code"] == "STALE_CONFIRMATION"
    assert booking.snapshot(sid)["bookings"] == []
    assert booking.snapshot(sid)["candidates"] == []


def test_persisted_idempotency_cancel_and_ownership(booking, request_data):
    sid, p = prepared(booking, request_data)
    booking.approve(sid, p["token"])
    receipt = commit(booking, sid, p)
    assert receipt["ok"]
    reopened = BookingService(booking.path, booking.now)
    assert commit(reopened, sid, p) == receipt
    assert len(reopened.snapshot(sid)["bookings"]) == 1
    assert reopened.execute(sid, p["token"], p["token"], "cancel")["code"] == "IDEMPOTENCY_MISMATCH"
    other = booking.new_session()
    with pytest.raises(BookingError):
        booking.prepare(other, 0, "cancel", receipt["data"]["booking_id"])
    cp = booking.prepare(sid, p["version"], "cancel", receipt["data"]["booking_id"])
    assert commit(booking, sid, cp)["code"] == "CONFIRMATION_REQUIRED"
    booking.approve(sid, cp["token"])
    cancelled = commit(booking, sid, cp)
    assert cancelled["data"]["status"] == "cancelled"
    assert commit(reopened, sid, cp) == cancelled
    assert reopened.snapshot(sid)["bookings"][0]["status"] == "cancelled"


def test_concurrent_same_slot_one_winner(booking, request_data):
    a, pa = prepared(booking, request_data)
    b, pb = prepared(booking, request_data)
    booking.approve(a, pa["token"])
    booking.approve(b, pb["token"])
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(commit, booking, sid, p) for sid, p in [(a, pa), (b, pb)]]
        results = [f.result() for f in futures]
    assert sorted(r["code"] for r in results) == ["CONFLICT", "OK"]
    assert sum(len(booking.snapshot(s)["bookings"]) for s in (a, b)) == 1


@pytest.mark.parametrize("mutation", ["capacity", "equipment", "qualification", "disabled", "expired"])
def test_recheck_rules_at_commit(booking, request_data, mutation):
    sid, p = prepared(booking, request_data)
    booking.approve(sid, p["token"])
    room = p["payload"]["candidate"]["room_id"]
    with closing(sqlite3.connect(booking.path)) as con, con:
        if mutation == "expired":
            con.execute("UPDATE proposals SET expires=0")
        else:
            field, value = {"capacity": ("capacity", 1), "equipment": ("equipment", "[]"),
                            "qualification": ("requires_lab", 1), "disabled": ("enabled", 0)}[mutation]
            con.execute(f"UPDATE rooms SET {field}=? WHERE room_id=?", (value, room))
    assert not commit(booking, sid, p)["ok"]
    assert booking.snapshot(sid)["bookings"] == []


def test_stale_model_result_and_fabricated_candidate(booking, request_data):
    sid, p = prepared(booking, request_data)
    old = p["version"]
    booking.begin_turn(sid, "Change date")
    with pytest.raises(BookingError, match="Requirements changed"):
        booking.update_requirements(sid, old, {"participants": 2})
    state = booking.snapshot(sid)
    assert booking.publish_candidates(sid, state["version"], [{"candidate_id": "invented"}]) == []


def test_real_mcp_write_roundtrip_and_no_approval_tool(booking, monkeypatch, request_data):
    monkeypatch.setenv("CAMPUS_DB", str(booking.path))
    monkeypatch.setenv("CAMPUS_NOW", "2026-10-20T09:00:00+08:00")
    sid, p = prepared(booking, request_data)

    async def run():
        async with server_connection(booking=True) as server:
            names = {t.name for t in await server.list_tools()}
            assert names == {"search_available_rooms", "search_policies", "get_room_schedule", "create_booking", "cancel_booking"}
            args = {"session_id": sid, "confirmation_token": p["token"], "request_key": p["token"]}
            assert decode_result(await server.call_tool("create_booking", args))["code"] == "CONFIRMATION_REQUIRED"
            booking.approve(sid, p["token"])
            result = decode_result(await server.call_tool("create_booking", args))
            assert result["ok"]
            assert decode_result(await server.call_tool("create_booking", args)) == result
    asyncio.run(run())


def test_controller_multiturn_conflict_requery_reconfirm(booking, monkeypatch, request_data):
    monkeypatch.setenv("CAMPUS_DB", str(booking.path))
    monkeypatch.setenv("CAMPUS_NOW", "2026-10-20T09:00:00+08:00")
    replies = [Interpretation(action="search", changed_fields=["participants"], values=RequirementValues(participants=6)),
               Interpretation(action="search", changed_fields=[k for k in request_data if k != "limit"],
                              values=RequirementValues(**{k: v for k, v in request_data.items() if k != "limit"})),
               Interpretation(action="search", changed_fields=["participants"], values=RequirementValues(participants=12))]

    async def parser(message, state):
        return replies.pop(0), {"model_requests": 0}

    controller = BookingController(booking, parser=parser)
    sid = booking.new_session()

    async def run():
        first = await controller.turn(sid, "6 people")
        assert "Please specify" in first["text"]
        await controller.turn(sid, "Remaining details")
        state = booking.snapshot(sid)
        old = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
        await controller.turn(sid, "12 people")
        with pytest.raises(BookingError):
            await controller.confirm(sid, old)
        state = booking.snapshot(sid)
        assert all(c["capacity"] >= 12 for c in state["candidates"])
        p = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
        c = p["payload"]["candidate"]
        # External actor grabs this slot after query, before confirmation.
        with closing(sqlite3.connect(booking.path)) as con, con:
            con.execute("INSERT INTO bookings VALUES ('race',?,?,?,'confirmed')", (c["room_id"], c["start_ts"], c["end_ts"]))
        conflict = await controller.confirm(sid, p)
        assert conflict["receipts"][0]["code"] == "CONFLICT"
        assert "new selection and confirmation" in conflict["text"]
        state = booking.snapshot(sid)
        assert state["bookings"] == []
        assert all(x["candidate_id"] != c["candidate_id"] for x in state["candidates"])
        new = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
        receipt = await controller.confirm(sid, new)
        assert receipt["receipts"][0]["ok"]
        assert (await controller.confirm(sid, new))["receipts"][0] == receipt["receipts"][0]
        cp = booking.prepare(sid, state["version"], "cancel", receipt["receipts"][0]["data"]["booking_id"])
        assert (await controller.confirm(sid, cp))["receipts"][0]["data"]["status"] == "cancelled"
    asyncio.run(run())

def test_concurrent_replay_of_same_approval(booking, request_data):
    from threading import Barrier

    sid, proposal = prepared(booking, request_data)
    booking.approve(sid, proposal["token"])
    ready = Barrier(2)

    def submit():
        ready.wait(timeout=5)
        return commit(booking, sid, proposal)

    with ThreadPoolExecutor(2) as pool:
        first, retry = [pool.submit(submit) for _ in range(2)]
        receipt = first.result()
        assert receipt["ok"] and retry.result() == receipt
    assert len(booking.snapshot(sid)["bookings"]) == 1
