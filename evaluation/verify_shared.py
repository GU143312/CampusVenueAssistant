"""Exercise the SDK MCP client and the FastAPI chat/confirmation endpoints on a fresh shared DB."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "database"))
import campus_dataset

QUERY = dict(
    date_local="2026-12-07",
    earliest_start="18:30",
    latest_end="19:00",
    duration_minutes=30,
    participants=2,
    required_equipment=[],
    room_id="B101",
    purpose="study",
)


async def sdk(write, cancel=False):
    from app.mcp_client import call_tool

    if cancel:
        identity = dict(session_id="sdk-session", user_id="sdk-student")
        bookings = (await call_tool("list_user_bookings", {"user_id": "sdk-student"}))["data"]["bookings"]
        proposal = (await call_tool("prepare_cancel", dict(**identity, booking_id=bookings[0]["booking_id"])))["data"]
        assert (await call_tool("confirm_booking", dict(**identity, action_id=proposal["pending_action"]["action_id"])))["ok"]
    reply = await call_tool("search_available_rooms", {"request": QUERY})
    first = reply["data"]["candidates"][0]
    discussion = await call_tool(
        "search_available_rooms", {"request": {**QUERY, "purpose": "discussion"}}
    )
    assert not discussion["data"]["candidates"]
    if write:
        data = (await call_tool("prepare_booking", dict(request=QUERY, session_id="sdk-session", user_id="sdk-student")))["data"]
        args = dict(action_id=data["pending_action"]["action_id"], candidate_id=data["candidates"][0]["candidate_id"],
                    user_id="sdk-student", session_id="sdk-session")
        result = await call_tool("confirm_booking", args)
        assert result["ok"], result
        assert (await call_tool("confirm_booking", args))["data"]["replayed"]
    return first["remaining_seats"]


def langchain(write, cancel=False):
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        identity = dict(session_id="langchain-test", user_id="langchain-student")
        if cancel:
            records = client.post("/api/chat", json={**identity, "message": "查看我的预约"}).json()["bookings"]
            proposal = client.post("/api/chat", json={**identity, "message": "取消预约 " + records[0]["booking_id"]}).json()
            assert proposal["status"] == "awaiting_confirmation"
            result = client.post(f"/api/actions/{proposal['pending_action']['action_id']}/confirm", json=identity)
            assert result.json()["status"] == "succeeded"
        resp = client.post(
            "/api/chat",
            json={
                **identity,
                "message": "12月7日18:30–19:00，预约B101，2人自习30分钟，只能这个时间。",
            },
        )
        resp.raise_for_status()
        proposal = resp.json()
        first = proposal["candidates"][0]
        assert first["room_id"] == "B101" and proposal["goal"]["purpose"] == "study"
        if write:
            action = proposal["pending_action"]["action_id"]
            confirm = client.post(
                f"/api/actions/{action}/confirm",
                json={
                    **identity,
                    **{k: first[k] for k in ("room_id", "start_at", "end_at")},
                },
            )
            confirm.raise_for_status()
            assert confirm.json()["status"] == "succeeded"
        return first["remaining_seats"]


def worker(project, role, env):
    exe = (
        project / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    result = subprocess.check_output(
        [exe, __file__, role], cwd=project, env=env, encoding="utf-8"
    )
    return json.loads(result.strip().splitlines()[-1])


def verify():
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "demo.sqlite"
        campus_dataset.initialize(path)
        env = {
            **os.environ,
            "CAMPUS_DB": str(path),
            "AGENT_DB_PATH": str(path),
            "CAMPUS_NOW": "2026-12-07T07:45:00+08:00",
            "AGENT_ENABLE_LLM": "false",
            "PYTHONIOENCODING": "utf-8",
        }
        one, two = ROOT / "subgroup_one_OpenAI_SDK", ROOT / "subgroup_two_LangChain"
        result = [
            worker(one, "sdk-write", env),
            worker(two, "langchain-read", env),
            worker(two, "langchain-write", env),
            worker(one, "sdk-read", env),
        ]
        assert result == [7, 5, 5, 3], result
        assert worker(one, "sdk-cancel", env) == 5
        assert worker(two, "langchain-cancel", env) == 7
        assert worker(one, "sdk-schedule", env) == worker(two, "langchain-schedule", env)
        print(
            "B101 2026-12-07 18:30–19:00 | SDK reads 7 and books 2 | LangChain reads 5 and books 2 | SDK reads 3 | SDK cancels: 5 | LangChain cancels: 7 | public schedules equal"
        )


if __name__ == "__main__":
    if len(sys.argv) == 1:
        verify()
    else:
        sys.path.insert(0, os.getcwd())
        role = sys.argv[1]
        if role.endswith("schedule"):
            if role.startswith("sdk"):
                from app.mcp_client import call_tool
                data = asyncio.run(call_tool("get_room_schedule", {"room_id": "C508", "date_local": "2026-12-08"}))["data"]
            else:
                from fastapi.testclient import TestClient
                from app.main import app
                with TestClient(app) as client:
                    response = client.get("/api/room-schedule", params={"room_id":"C508", "date_local":"2026-12-08"})
                    response.raise_for_status()
                    data = response.json()
            print(json.dumps(data))
        else:
            print(asyncio.run(sdk(role.endswith("write"), role.endswith("cancel"))) if role.startswith("sdk")
                  else langchain(role.endswith("write"), role.endswith("cancel")))
