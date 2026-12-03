"""Exercise the SDK MCP client and the FastAPI chat/confirmation endpoints on a fresh shared DB."""

import asyncio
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


async def sdk(write):
    from app.mcp_client import call_tool

    reply = await call_tool("search_available_rooms", {"request": QUERY})
    first = reply["data"]["candidates"][0]
    discussion = await call_tool(
        "search_available_rooms", {"request": {**QUERY, "purpose": "discussion"}}
    )
    assert not discussion["data"]["candidates"]
    if write:
        args = dict(
            request=QUERY,
            candidate_id=first["candidate_id"],
            user_id="sdk-student",
            request_id="sdk-b101-test",
            legs=[
                {k: l[k] for k in ("room_id", "start_at", "end_at")}
                for l in first["legs"]
            ],
        )
        result = await call_tool("confirm_booking", args)
        assert result["ok"], result
        assert (await call_tool("confirm_booking", args))["data"]["replayed"]
    return first["remaining_seats"]


def langchain(write):
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        identity = dict(session_id="langchain-test", user_id="langchain-student")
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
    return int(result.strip().splitlines()[-1])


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
        print(
            "B101 2026-12-07 18:30–19:00 | SDK reads 7 and books 2 | LangChain reads 5 and books 2 | SDK reads 3"
        )


if __name__ == "__main__":
    if len(sys.argv) == 1:
        verify()
    else:
        sys.path.insert(0, os.getcwd())
        role = sys.argv[1]
        print(
            asyncio.run(sdk(role.endswith("write")))
            if role.startswith("sdk")
            else langchain(role.endswith("write"))
        )
