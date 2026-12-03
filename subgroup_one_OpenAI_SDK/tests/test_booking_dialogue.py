import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from app.ui import chat_form, confirm_form, search_form
from agent_layer.booking_dialogue import offline
from domain.booking_service import BookingService
from domain.query_service import QueryService
from storage.repository import campus_dataset

EMPTY = ("", None, None, None, None, [], "不限", "无偏好", None, "", "", False, True)


def test_slow_query_cannot_replace_latest_revision(db, request_data, monkeypatch):
    service = BookingService(db)
    entered, resume = Event(), Event()
    search = QueryService.search

    def delayed(self, payload):
        if payload["participants"] == 6:
            entered.set()
            assert resume.wait(10)
        return search(self, payload)

    monkeypatch.setattr(QueryService, "search", delayed)
    with ThreadPoolExecutor(2) as pool:
        slow = pool.submit(service.prepare_booking, request_data, "s", "u")
        assert entered.wait(10)
        try:
            latest = service.prepare_booking(request_data | {"participants":10}, "s", "u")["data"]
        finally:
            resume.set()
        assert slow.result()["code"] == "STALE_REQUIREMENTS"
    assert service.confirm(latest["pending_action"]["action_id"], "s", "u", latest["candidates"][0]["candidate_id"])["ok"]


def test_dialogue_to_booking_conflict_and_reconfirm(db, monkeypatch):
    monkeypatch.setenv("CAMPUS_DB", str(db))
    svc = BookingService(db)

    async def run():
        async def say(text, previous=None):
            return await chat_form(text, "offline", previous[0] if previous else [],
                previous[1] if previous else [], "s", "u", *(previous[9:] if previous else EMPTY))

        first = await say("周五，6人，需要投影")
        assert "还需要" in first[3] and first[7] is None
        second = await say("15:30–19:30，两小时，小组讨论，最好在C座", first)
        before = second[7]["data"]
        third = await say("改成10人", second)
        current = third[7]["data"]
        scope = current["searched_scope"]
        assert (scope["participants"],scope["required_equipment"],scope["preferred_building"]) == (10,["projector"],"C")
        assert scope["date_local"] == "2026-12-11" and scope["duration_minutes"] == 120
        assert all(c["capacity"] >= 10 for c in current["candidates"])
        assert svc.confirm(before["pending_action"]["action_id"], "s", "u", before["candidates"][0]["candidate_id"])["code"] == "INVALID_ACTION"
        chosen = current["candidates"][0]
        campus_dataset.reserve(db,"rival",chosen["legs"],"discussion",10,"race",campus_dataset.scenario_now())
        conflict = await confirm_form(third[7], chosen["candidate_id"], "u","s")
        assert conflict[2]["value"] is None and not svc.list_bookings("u")["data"]["bookings"]
        replacement = conflict[3]
        assert replacement["data"]["pending_action"]["action_id"] != current["pending_action"]["action_id"]
        assert replacement["data"]["searched_scope"] == scope
        choice = replacement["data"]["candidates"][0]["candidate_id"]
        for _ in range(2):
            assert "CONFIRMED" in (await confirm_form(replacement, choice, "u","s"))[0]
        assert len({r["plan_id"] for r in svc.list_bookings("u")["data"]["bookings"]}) == 1
    asyncio.run(run())


def test_partial_requires_selection_and_shows_gap(db, monkeypatch):
    monkeypatch.setenv("CAMPUS_DB",str(db))
    result = asyncio.run(search_form("s","u","2026-12-09","14:00","16:00",120,18,["projector"],
                                    "不限","C","discussion",None,None,False,True))
    assert "实际 105 分钟，少 15 分钟，换房 1 次" in result[0]
    assert result[3]["value"] is None
    asyncio.run(confirm_form(result[4], None, "u", "s"))
    assert not BookingService(db).list_bookings("u")["data"]["bookings"]


def test_offline_patch_preserves_constraints_and_blocks_unknown():
    changed = offline("改成10人，不需要投影了", {"required_equipment":["whiteboard","projector"]})
    assert changed.patch() == {"participants":10, "required_equipment":["whiteboard"]}
    assert not changed.unresolved
    assert "request" in offline("10人，必须有钢琴", {}).unresolved
    assert "earliest_start" in offline("明天9点", {}).unresolved


@pytest.mark.parametrize("mode", ["offline","model"])
def test_unavailable_invalidation_never_searches(monkeypatch, mode):
    from app import ui
    async def unavailable(name, args):
        assert name == "invalidate_actions"
        return {"ok":False,"error":{"message":"执行结果未知"}}
    monkeypatch.setattr(ui, "safe_tool", unavailable)
    out = asyncio.run(chat_form("改成6人",mode,[],[],"s","u",*EMPTY))
    assert "未知" in out[3] and out[7] is None
