"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.

Offline by default. --live explicitly enables three real model calls. Everything
else (MCP, SQLite, confirmation, conflict injection, cancellation) is real in both
modes. Temporary database, fixed clock; no changes to either demo database.
"""
import argparse
import asyncio
import json
import os
import sqlite3
import tempfile
import sys
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from agent_layer.dialogue import Interpretation, RequirementValues, interpret
from app.booking_controller import BookingController
from domain.booking_service import BookingError, BookingService
from domain.query_service import TZ
from scripts.seed import seed


async def scenario(live=False):
    previous = {k: os.environ.get(k) for k in ("CAMPUS_DB", "CAMPUS_NOW")}
    try:
        with tempfile.TemporaryDirectory(prefix="campus-acceptance-") as directory:
            path = Path(directory) / "test.sqlite"
            seed(path, date(2026, 12, 3))
            os.environ.update(CAMPUS_DB=str(path), CAMPUS_NOW="2026-12-03T09:00:00+08:00")
            service = BookingService(path, datetime(2026, 12, 3, 9, tzinfo=TZ))
            service.initialize()
            req = dict(date_local="2026-12-04", earliest_start="15:30", latest_end="19:30",
                       participants=6, duration_minutes=120, required_equipment=["projector"], preferred_building="C")
            scripted = [Interpretation(action="search", changed_fields=["participants"], values=RequirementValues(participants=6)),
                        Interpretation(action="search", changed_fields=list(req), values=RequirementValues(**req)),
                        Interpretation(action="search", changed_fields=["participants"], values=RequirementValues(participants=12))]

            async def parser(message, state):
                return await interpret(message, state) if live else (scripted.pop(0), {"model_requests": 0})

            controller = BookingController(service, parser=parser)
            sid = service.new_session()
            metrics = []
            first = await controller.turn(sid, "We are 6 people. Find a room.")
            metrics.append(first["metrics"])
            assert first["text"].startswith(("Please specify:", "Please clarify:")), first["text"]
            initial = service.snapshot(sid)
            assert initial["requirements"].get("participants") == 6 and not initial["candidates"]
            second = await controller.turn(sid, "2026-12-04, between 15:30 and 19:30, for 120 minutes, projector required, preferably Building C.")
            metrics.append(second["metrics"])
            state = service.snapshot(sid)
            assert state["candidates"], second["text"]
            old = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
            third = await controller.turn(sid, "Change the number of participants to 12. Keep all other requirements.")
            metrics.append(third["metrics"])
            state = service.snapshot(sid)
            assert state["requirements"]["participants"] == 12, third["text"]
            assert state["candidates"] and all(c["capacity"] >= 12 for c in state["candidates"]), third["text"]
            try:
                await controller.confirm(sid, old)
                raise AssertionError("Old confirmation unexpectedly accepted")
            except BookingError:
                pass
            pending = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
            c = pending["payload"]["candidate"]
            with closing(sqlite3.connect(path)) as con, con:
                con.execute("INSERT INTO bookings VALUES ('injected-race',?,?,?,'confirmed')", (c["room_id"], c["start_ts"], c["end_ts"]))
            conflict = await controller.confirm(sid, pending)
            assert conflict["receipts"][0]["code"] == "CONFLICT"
            state = service.snapshot(sid)
            assert not state["bookings"] and state["candidates"]
            new = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
            committed = await controller.confirm(sid, new)
            receipt = committed["receipts"][0]
            assert receipt["ok"]
            assert (await controller.confirm(sid, new))["receipts"][0] == receipt
            cancellation = service.prepare(sid, state["version"], "cancel", receipt["data"]["booking_id"])
            cancelled = await controller.confirm(sid, cancellation)
            assert cancelled["receipts"][0]["data"]["status"] == "cancelled"
            assert service.snapshot(sid)["bookings"][0]["status"] == "cancelled"
            return {"mode": "live_model" if live else "scripted_parser_real_mcp", "passed": True,
                    "checks": ["clarify", "search", "headcount_change", "stale_confirmation_rejected",
                               "commit_conflict", "alternatives_without_write", "reconfirm", "idempotent_retry", "cancel"],
                    "turn_metrics": metrics}
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        result = asyncio.run(scenario(args.live))
    except AssertionError as exc:
        result = {"mode": "live_model" if args.live else "scripted_parser_real_mcp", "passed": False, "error": str(exc)}
    except Exception as exc:
        result = {"mode": "live_model" if args.live else "scripted_parser_real_mcp", "passed": False, "error_type": type(exc).__name__}
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["passed"] else 1)
