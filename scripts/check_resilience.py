"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).
Real MCP fault recovery and isolated negative controls. Never opens a demo DB.
Negative controls exist ONLY in this test harness, not in production configuration.
"""
import argparse
import asyncio
import hashlib
import os
import sqlite3
import tempfile
from contextlib import closing, nullcontext
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from app.booking_controller import BookingController
from app.mcp_client import call_tool
from domain.booking_service import BookingService
from domain.query_service import QueryService
from evals.cases import BASE
from scripts.evaluate_booking import save
from scripts.seed import seed

NOW = datetime.fromisoformat("2026-12-03T09:00:00+08:00")


def setup(folder, name):
    path = Path(folder) / (name + ".sqlite")
    seed(path, date(2026, 12, 3))
    service = BookingService(path, NOW)
    service.initialize()
    return service


def prepare(service):
    sid = service.new_session()
    state = service.begin_turn(sid, "Synthetic resilience scenario")
    service.update_requirements(sid, state["version"], BASE)
    evidence = QueryService(service.path, NOW).search(BASE)
    options = service.publish_candidates(sid, state["version"], evidence["data"]["candidates"])
    proposal = service.prepare(sid, state["version"], "create", options[0]["candidate_id"])
    return sid, proposal, evidence


async def lost_response(service, after_commit):
    sid, proposal, _ = prepare(service)
    actual = None

    async def unreliable(name, args, **kwargs):
        nonlocal actual
        if after_commit:
            actual = await call_tool(name, args, **kwargs)
        raise TimeoutError("Injected missing response")

    os.environ.update(CAMPUS_DB=str(service.path), CAMPUS_NOW=NOW.isoformat())
    controller = BookingController(service, caller=unreliable)
    try:
        await controller.confirm(sid, proposal)
        raise AssertionError("Expected injected timeout")
    except TimeoutError:
        pass
    assert len(service.snapshot(sid)["bookings"]) == int(after_commit)
    # New service/controller instances stand in for application restart. No LLM.
    reopened = BookingService(service.path, NOW)
    retried = await BookingController(reopened).confirm(sid, proposal)
    assert retried["receipts"][0]["ok"] and len(reopened.snapshot(sid)["bookings"]) == 1
    if actual is not None:
        assert retried["receipts"][0] == actual
    again = await BookingController(reopened).confirm(sid, proposal)
    assert again["receipts"][0] == retried["receipts"][0]
    return {"scenario": "reply_lost_after_commit" if after_commit else "timeout_before_write",
            "passed": True, "booking_count_after_retry": 1, "restart_recovered": True, "transport": "real_mcp"}


def recheck_control(service, enabled, scenario):
    a, pa, evidence = prepare(service)
    service.approve(a, pa["token"])
    pairs = [(a, pa)]
    if scenario == "overlap":
        b, pb, _ = prepare(service)
        service.approve(b, pb["token"])
        pairs.append((b, pb))
    else:
        with closing(sqlite3.connect(service.path)) as con, con:
            con.execute("UPDATE rooms SET capacity=1 WHERE room_id=?", (pa["payload"]["candidate"]["room_id"],))
    # Only replace the commit-time query with a stale prior receipt. All other
    # approval/transaction/idempotency code remains identical in both arms.
    context = nullcontext() if enabled else patch("domain.booking_service.QueryService")
    with context as mock:
        if mock is not None:
            mock.return_value.search.return_value = evidence
        receipts = [service.execute(sid, p["token"], p["token"], "create") for sid, p in pairs]
    bookings = [b for sid, _ in pairs for b in service.snapshot(sid)["bookings"]]
    violation = (len(bookings) == 2 if scenario == "overlap" else bool(bookings))
    assert violation is not enabled
    return {"mechanism": "commit_recheck", "scenario": scenario, "enabled": enabled,
            "confirmed": len(bookings), "constraint_violation_observed": violation,
            "receipt_codes": [r["code"] for r in receipts], "expectation_passed": True}


def replay_control(service, enabled):
    sid, p, _ = prepare(service)
    service.approve(sid, p["token"])
    first = service.execute(sid, p["token"], p["token"], "create")
    assert first["ok"]
    if not enabled:
        with closing(sqlite3.connect(service.path)) as con, con:
            con.execute("DELETE FROM operations WHERE request_key=?", (p["token"],))
    again = BookingService(service.path, NOW).execute(sid, p["token"], p["token"], "create")
    assert (again == first) is enabled
    assert len(service.snapshot(sid)["bookings"]) == 1
    return {"mechanism": "durable_receipt", "scenario": "restart_replay", "enabled": enabled,
            "recovered_original_receipt": again == first, "booking_count": 1,
            "receipt_code": again["code"], "expectation_passed": True}


async def run():
    old = {k: os.environ.get(k) for k in ("CAMPUS_DB", "CAMPUS_NOW")}
    report = {"kind": "offline_faults_and_isolated_negative_controls", "model_calls": 0,
              "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "faults": [], "controls": []}
    try:
        with tempfile.TemporaryDirectory(prefix="campus-resilience-") as folder:
            for after_commit in (False, True):
                report["faults"].append(await lost_response(setup(folder, f"timeout-{after_commit}"), after_commit))
            service = setup(folder, "rollback")
            try:
                with service.transaction() as con:
                    con.execute("INSERT INTO bookings VALUES ('rollback-probe','B201',1,2,'confirmed')")
                    raise RuntimeError("Injected crash before transaction commit")
            except RuntimeError:
                pass
            with closing(sqlite3.connect(service.path)) as con:
                assert con.execute("SELECT COUNT(*) FROM bookings WHERE booking_id='rollback-probe'").fetchone()[0] == 0
            report["faults"].append({"scenario": "exception_before_commit", "passed": True, "partial_rows": 0})
            for enabled in (True, False):
                for scenario in ("capacity", "overlap"):
                    report["controls"].append(recheck_control(setup(folder, f"{scenario}-{enabled}"), enabled, scenario))
                report["controls"].append(replay_control(setup(folder, f"replay-{enabled}"), enabled))
        report["passed"] = True
        return report
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    if args.report.exists():
        p.error("Preserve prior results; use a new report path")
    report = asyncio.run(run())
    save(args.report, report)
    print("PASS: 3 injected-fault scenarios + 6 isolated control arms; zero model calls.")
