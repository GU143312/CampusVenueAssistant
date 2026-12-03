"""Compare the two query paths and test booking visibility in a temporary database."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SDK = ROOT / "subgroup_one_OpenAI_SDK"
LANGCHAIN = ROOT / "subgroup_two_LangChain"
sys.path.insert(0, str(ROOT / "database"))
from field_contract import EQUIPMENT_LABELS, ROOM_FIELDS

REQUEST = {"date_local": "2026-10-23", "earliest_start": "15:30", "latest_end": "19:30",
           "duration_minutes": 120, "participants": 6, "required_equipment": ["projector"],
           "preferred_building": "C"}
CANDIDATE_FIELDS = (*ROOM_FIELDS, "start_at", "end_at")


def comparable(rows):
    projected = [{key: row[key] for key in CANDIDATE_FIELDS} for row in rows]
    return sorted(projected, key=lambda r: (r["room_id"], r["start_at"]))


def worker(project, role, env):
    interpreter = project / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    output = subprocess.check_output([interpreter, __file__, role], cwd=project, env=env,
                                     encoding="utf-8", timeout=120)
    return json.loads(output)


async def sdk_slots():
    from app.mcp_client import call_tool

    receipt = await call_tool("search_available_rooms", {"request": {**REQUEST, "limit": 20}})
    assert receipt["ok"], receipt
    return comparable(receipt["data"]["candidates"])


async def langchain_book():
    from app.agent.coordinator import BookingCoordinator
    from app.config import Settings
    from app.db import Database
    from app.schemas import BookingGoal, ChatRequest

    settings = Settings.from_env()
    db = Database(settings.db_path)
    db.initialize()
    coordinator = BookingCoordinator(db, settings)
    goal = BookingGoal(booking_date=REQUEST["date_local"], earliest_start=REQUEST["earliest_start"],
                       latest_end=REQUEST["latest_end"], attendees=REQUEST["participants"],
                       duration_minutes=REQUEST["duration_minutes"],
                       required_features=[EQUIPMENT_LABELS[c] for c in REQUEST["required_equipment"]],
                       preferred_buildings=[REQUEST["preferred_building"] + "座"])
    run_id = db.create_run("compare", "reader", "search", goal.model_dump(mode="json"), "searching")
    rows = await coordinator.tools.search_available_rooms(run_id, goal)
    slots = sorted([row["room_id"], row["start_at"]] for row in rows)
    identity = {"user_id": "evaluation", "session_id": "compare"}
    proposal = await coordinator.chat(ChatRequest(**identity, message=
        "10月23日下午三点半以后，六个人，用两小时，要投影，最好在C座。"))
    candidate = proposal.candidates[0]
    selected = [candidate.room_id, candidate.start_at]
    assert selected in slots
    assert not db.list_user_bookings("evaluation")
    result = await coordinator.confirm_action(proposal.pending_action.action_id, **identity,
                                              room_id=candidate.room_id, start_at=candidate.start_at,
                                              end_at=candidate.end_at)
    assert result.status.value == "succeeded", result
    return comparable(rows), selected


def verify():
    with tempfile.TemporaryDirectory() as temp:
        path = str(Path(temp) / "comparison.sqlite")
        env = {**os.environ, "CAMPUS_DB": path, "AGENT_DB_PATH": path, "AGENT_ENABLE_LLM": "false",
               "CAMPUS_NOW": "2026-10-20T09:00:00+08:00", "PYTHONIOENCODING": "utf-8"}
        subprocess.run([sys.executable, ROOT / "database/campus_dataset.py", "--db", path],
                       env=env, check=True, stdout=subprocess.DEVNULL)
        initial = worker(SDK, "sdk", env)
        slots, booked = worker(LANGCHAIN, "langchain", env)
        assert len(initial) == 16 and slots == initial, (slots, initial)
        after = worker(SDK, "sdk", env)
        after_keys = {(r["room_id"], r["start_at"]) for r in after}
        initial_keys = {(r["room_id"], r["start_at"]) for r in initial}
        assert tuple(booked) not in after_keys and after_keys < initial_keys
        print(f"PASS: 16 candidates match across all 11 fields. Confirmed {booked}; SDK excluded the booked slot.")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        verify()
    else:
        role = sys.argv[1]
        sys.path.insert(0, str(SDK if role == "sdk" else LANGCHAIN))
        print(json.dumps(asyncio.run(sdk_slots() if role == "sdk" else langchain_book())))
