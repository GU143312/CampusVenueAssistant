import pytest

from app.agent.parser import parse_goal, parse_duration
from app.schemas import ChatRequest, RunStatus
from test_agent_flow import app_core


def test_half_hour_purpose_and_route_changes():
    assert parse_duration("半小时") == 30
    assert parse_duration("一个半小时") == 90
    first = parse_goal("12月7日18:30，我一个人想预约B101半小时，只坐电梯")
    assert first.duration_minutes == 30 and first.attendees == 1
    assert first.purpose is None and "用途（自习还是讨论）" in first.missing_fields()
    second = parse_goal("自习，现在可以走楼梯了", first)
    assert second.purpose == "study" and not second.lift_only
    assert second.room_id == "B101" and second.duration_minutes == 30


@pytest.mark.asyncio
async def test_ambiguous_purpose_is_clarified_before_proposal(app_core):
    db, agent = app_core
    identity = dict(session_id="purpose-session", user_id="purpose-user")
    first = await agent.chat(ChatRequest(**identity, message="12月7日18:30，我一个人想预约B101半小时"))
    assert first.status == RunStatus.COLLECTING and first.pending_action is None
    assert "用途" in first.message
    second = await agent.chat(ChatRequest(**identity, message="自习"))
    assert second.status == RunStatus.AWAITING_CONFIRMATION
    assert not db.list_user_bookings(identity["user_id"])


@pytest.mark.asyncio
async def test_session_collision_does_not_reuse_other_user_goal(app_core):
    _, agent = app_core
    await agent.chat(ChatRequest(message="12月7日18:30，B101，2人自习半小时", session_id="same-session", user_id="user-one"))
    other = await agent.chat(ChatRequest(message="改为3个人", session_id="same-session", user_id="user-two"))
    assert other.status == RunStatus.COLLECTING
    assert other.goal.room_id is None and other.goal.purpose is None


@pytest.mark.asyncio
async def test_superseded_and_wrong_identity_rejected(app_core):
    db, agent = app_core
    identity = dict(session_id="safe-session", user_id="safe-user")
    first = await agent.chat(ChatRequest(**identity, message="12月7日18:30，B101，2人自习半小时"))
    await agent.chat(ChatRequest(**identity, message="改为3个人"))
    candidate = first.candidates[0]
    fields = {k: getattr(candidate, k) for k in ("room_id", "start_at", "end_at")}
    with pytest.raises(ValueError):
        await agent.confirm_action(first.pending_action.action_id, **identity, **fields)
    from app.db import AuthorizationError
    with pytest.raises(AuthorizationError):
        await agent.confirm_action(first.pending_action.action_id, session_id="wrong-session", user_id="safe-user", **fields)
    assert not db.list_user_bookings("safe-user")


def test_schedule_public_data(app_core):
    db, _ = app_core
    schedule = db.room_schedule("C508", "2026-12-08")
    assert schedule["busy"]
    assert all(set(row) == {"kind", "seats", "start_local", "end_local"} for row in schedule["busy"])
    with pytest.raises(ValueError):
        db.room_schedule("unknown", "2026-12-08")


@pytest.mark.asyncio
async def test_expiry_and_replay_cannot_switch_candidate(app_core):
    db, agent = app_core
    identity = dict(session_id="expiry-session", user_id="expiry-user")
    result = await agent.chat(ChatRequest(**identity, message="12月7日18:30–20:00，2人自习半小时"))
    first = result.candidates[0]
    fields = {k: getattr(first, k) for k in ("room_id", "start_at", "end_at")}
    with db.connect() as con:
        con.execute("UPDATE pending_actions SET expires_at='2000-01-01T00:00:00' WHERE action_id=?", (result.pending_action.action_id,))
    with pytest.raises(ValueError, match="过期"):
        await agent.confirm_action(result.pending_action.action_id, **identity, **fields)
    result = await agent.chat(ChatRequest(**identity, message="仍然按这个条件查询"))
    first = result.candidates[0]
    fields = {k: getattr(first, k) for k in ("room_id", "start_at", "end_at")}
    await agent.confirm_action(result.pending_action.action_id, **identity, **fields)
    other = next(c for c in result.candidates if (c.room_id,c.start_at,c.end_at) != (first.room_id,first.start_at,first.end_at))
    with pytest.raises(ValueError, match="更换"):
        await agent.confirm_action(result.pending_action.action_id, **identity,
            **{k: getattr(other, k) for k in ("room_id", "start_at", "end_at")})


@pytest.mark.asyncio
async def test_mcp_accepts_aligned_query_inputs(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_DB_PATH", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("AGENT_ENABLE_LLM", "false")
    from fastmcp import Client
    from app import mcp_server
    async with Client(mcp_server.mcp) as client:
        result = await client.call_tool("search_available_rooms", dict(user_id="mcp-student",
            booking_date="2026-12-07", earliest_start="18:30", latest_end="19:00", duration_minutes=30,
            attendees=2, purpose="study", room_id="B101", required_building="B", origin="LIB3",
            lift_only=True, flexible_time=False, required_features=[]))
        assert not result.is_error
        data = result.data
        assert data and data[0]["room_id"] == "B101"
        assert all(c["end_at"] <= "2026-12-07T19:00:00" for c in data)
        schedule = await client.call_tool("get_room_schedule", dict(room_id="C508", date_local="2026-12-08"))
        assert schedule.data["busy"]


@pytest.mark.asyncio
async def test_split_plan_cancel_preview_and_ownership(app_core):
    db, agent = app_core
    identity = dict(session_id="split-session", user_id="split-user")
    proposal = await agent.chat(ChatRequest(**identity, message="12月9日14:00–16:00，18个人讨论两小时，要投影"))
    split = next(c for c in proposal.candidates if len(c.legs) == 2)
    result = await agent.confirm_action(proposal.pending_action.action_id, **identity,
        **{k: getattr(split, k) for k in ("room_id", "start_at", "end_at")})
    bid = result.bookings[0]["booking_id"]
    foreign = await agent.chat(ChatRequest(session_id="other-session", user_id="other-user", message="取消预约 " + bid))
    assert foreign.status == RunStatus.BLOCKED
    preview = await agent.chat(ChatRequest(**identity, message="取消预约 " + bid))
    assert len(preview.bookings) == 2 and "全部分段" in preview.message
    assert len(db.list_user_bookings("split-user")) == 2
    await agent.confirm_action(preview.pending_action.action_id, **identity)
    assert not db.list_user_bookings("split-user")
