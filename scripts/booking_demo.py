"""Interactive classroom demo for Haojun's MCP and transaction walkthrough."""
import asyncio
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.mcp_client import decode_result, server_connection
from domain.booking_service import BookingService
from scripts.seed import seed


async def run():
    req = dict(date_local="2026-10-23", earliest_start="15:30", latest_end="17:30",
               duration_minutes=120, participants=6, required_equipment=["projector"])
    with TemporaryDirectory() as tmp, patch.dict(os.environ, CAMPUS_DB=str(Path(tmp) / "classroom.sqlite"),
                                                 CAMPUS_NOW="2026-10-20T09:00:00+08:00"):
        svc = BookingService()
        seed(svc.path, date(2026, 10, 20))
        svc.initialize()
        async with server_connection(booking=True) as server:
            async def call(tool, args):
                return decode_result(await server.call_tool(tool, args))

            result = await call("search_available_rooms", {"request": req})
            if not result["ok"]:
                raise RuntimeError(result["error"])
            option = next(c for c in result["data"]["candidates"] if c["room_id"] == "B201")

            def prepare():
                sid = svc.new_session()
                version = svc.begin_turn(sid, "B201 classroom demo")["version"]
                svc.update_requirements(sid, version, req)
                svc.publish_candidates(sid, version, [option])
                return sid, svc.prepare(sid, version, "create", option["candidate_id"])

            async def execute(sid, proposal):
                token = proposal["token"]
                return await call(proposal["kind"] + "_booking", {
                    "session_id": sid, "confirmation_token": token, "request_key": token})

            sid, proposal = prepare()
            other_sid, other = prepare()
            def active():
                return sum(b["status"] == "confirmed" for s in (sid, other_sid)
                           for b in svc.snapshot(s)["bookings"])

            print("B201 | 23 Oct 2026 | 15:30-17:30 (UTC+08) | 6 people | projector")
            if input("Confirm booking and simulate a competing request? [y/N] ").strip().lower() != "y":
                print("Stopped. No booking created.")
                return
            svc.approve(sid, proposal["token"])
            first = await execute(sid, proposal)
            if not first["ok"]:
                raise RuntimeError(first["error"])
            booking = first["data"]["booking_id"]
            retry = await execute(sid, proposal)
            print(f"Create and retry: same receipt = {first == retry}, booking = {booking}, active = {active()}")
            svc.approve(other_sid, other["token"])
            conflict = await execute(other_sid, other)
            print(f"Competing simulated submission: {conflict['code']}, active = {active()}")
            if input(f"Confirm cancellation of {booking}? [y/N] ").strip().lower() == "y":
                cancel = svc.prepare(sid, proposal["version"], "cancel", booking)
                svc.approve(sid, cancel["token"])
                receipt = await execute(sid, cancel)
                replay = await execute(sid, cancel)
                print(f"Cancel and retry: {receipt['data']['status']}, same receipt = {receipt == replay}, active = {active()}")


if __name__ == "__main__":
    asyncio.run(run())
