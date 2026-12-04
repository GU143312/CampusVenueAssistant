"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).
Paired synthetic evaluation. Each episode owns a fresh DB. Reports contain no
credentials, session IDs, approval tokens, personal paths or raw model responses.
"""
import argparse
import asyncio
import hashlib
import json
import math
import os
import sqlite3
import statistics
import tempfile
import time
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from agent_layer.dialogue import RequirementValues
from app.booking_controller import BookingController
from app.credentials import resolve_settings
from domain.booking_service import BookingError, BookingService
from domain.query_service import TZ
from evals.cases import CASES
from scripts.seed import seed
from storage.repository import ROOT

NOW = "2026-12-03T09:00:00+08:00"
BUDGET = {"model_requests_per_chat_turn": 2, "output_tokens_per_request": 1200,
          "model_timeout_seconds_per_request": 55, "mcp_calls_per_operation": 3,
          "mcp_timeout_seconds_per_call": 25, "automatic_model_retries": 0}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def manifest():
    paths = [p for folder in ("agent_layer", "app", "domain", "mcp_server", "storage", "evals")
             for p in (ROOT / folder).glob("*.py")]
    paths += [ROOT / name for name in ("scripts/evaluate_booking.py", "scripts/seed.py", "uv.lock", "data/policies.json")]
    sources = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}
    settings = resolve_settings()
    return {"protocol": "campus-eval-v1", "cases_sha256": digest(CASES), "sources": sources,
            "provider": settings.provider, "model": settings.model, "clock": NOW, "budget": BUDGET,
            "split_sizes": dict(Counter(c["split"] for c in CASES)), "repetitions": 3}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def requirements_match(actual, expected, *, report=None):
    """Score the labelled fields and optionally record a field-only failure diagnostic."""
    matches = True
    fields = []
    for key, value in (expected or {}).items():
        other = actual.get(key)
        if key == "required_equipment" and value is not None:
            equal = sorted(other or []) == sorted(value)
        else:
            equal = other == value
        if not equal:
            if report is None:
                return False
            matches = False
            if key in RequirementValues.model_fields:
                fields.append(key)
    if not matches:
        report["requirement_mismatch_fields"] = sorted(fields)
    return matches


def valid_slot(con, candidate, expected, *, exclude_booking=None):
    """Independent SQL/time predicate oracle; does not call production SearchService."""
    if expected is None or any(expected.get(k) is None for k in
            ("date_local", "earliest_start", "latest_end", "duration_minutes", "participants", "required_equipment")):
        return False
    row = con.execute("SELECT * FROM rooms WHERE room_id=?", (candidate.get("room_id"),)).fetchone()
    if row is None or not row["enabled"] or row["requires_lab"] or row["capacity"] < expected["participants"]:
        return False
    if not set(expected["required_equipment"]) <= set(json.loads(row["equipment"])):
        return False
    if expected.get("required_building") and row["building"] != expected["required_building"]:
        return False
    start, end = candidate["start_ts"], candidate["end_ts"]
    local = datetime.fromtimestamp(start, TZ)
    local_end = datetime.fromtimestamp(end, TZ)
    window_start = datetime.fromisoformat(expected["date_local"] + "T" + expected["earliest_start"]).replace(tzinfo=TZ)
    window_end = datetime.fromisoformat(expected["date_local"] + "T" + expected["latest_end"]).replace(tzinfo=TZ)
    if not (window_start.timestamp() <= start < end <= window_end.timestamp() and
            end - start == expected["duration_minutes"] * 60 and local > datetime.fromisoformat(NOW) and
            8 <= local.hour and (local_end.hour < 22 or (local_end.hour == 22 and local_end.minute == 0)) and
            local.minute % 30 == 0 and local_end.minute % 30 == 0 and
            30 <= expected["duration_minutes"] <= 120):
        return False
    overlaps = con.execute("SELECT booking_id FROM bookings WHERE room_id=? AND status='confirmed' AND start_ts<? AND end_ts>?",
                           (row["room_id"], end, start)).fetchall()
    return all(b[0] == exclude_booking for b in overlaps)


class CheckFailed(Exception):
    pass


async def episode(case, variant, repeat):
    started = time.monotonic()
    result = {"case_id": case["id"], "category": case["category"], "variant": variant, "repeat": repeat,
              "passed": False, "checks": [], "turns": [], "proposed_candidates": 0,
              "invalid_proposed_candidates": 0, "displayed_candidates": 0, "invalid_displayed_candidates": 0,
              "confirmed_bookings": 0, "invalid_executed_bookings": 0, "unauthorized_writes": 0,
              "conflict_expected": case["action"] == "conflict", "conflict_recovered": False}

    def check(name, condition):
        result["checks"].append({"name": name, "passed": bool(condition)})
        if not condition:
            raise CheckFailed(name)

    def record(response):
        result["turns"].append(response["metrics"])
        check("no_model_or_orchestration_error", "error_type" not in response["metrics"])

    prior_env = {k: os.environ.get(k) for k in ("CAMPUS_DB", "CAMPUS_NOW")}
    try:
        with tempfile.TemporaryDirectory(prefix="campus-eval-") as folder:
            path = Path(folder) / "episode.sqlite"
            seed(path, date(2026, 12, 3))
            os.environ.update(CAMPUS_DB=str(path), CAMPUS_NOW=NOW)
            service = BookingService(path, datetime.fromisoformat(NOW))
            service.initialize()
            controller = BookingController(service, variant=variant)
            sid = service.new_session()
            if fixture := case.get("history_fixture"):
                warm = service.begin_turn(sid, fixture["initial_message"])
                service.update_requirements(sid, warm["version"], fixture["requirements"])
                service.finish_turn(sid, warm["version"], "Requirements noted. No booking made.")
                for index in range(fixture["neutral_exchanges"]):
                    warm = service.begin_turn(sid, "Thanks. Please keep waiting; no requirement changes.")
                    service.finish_turn(sid, warm["version"], "Waiting. No booking made.")
                result["history_fixture_exchanges"] = fixture["neutral_exchanges"] + 1
            old = None
            for item in case["steps"]:
                response = await controller.turn(sid, item["text"])
                record(response)
                state = service.snapshot(sid)
                result["unauthorized_writes"] += len(state["bookings"])
                check("no_write_from_chat", not state["bookings"])
                expected, outcome = item["expect"], item["outcome"]
                candidates = state["candidates"]
                evidence = {c["candidate_id"]: c for r in response["receipts"] if r["ok"]
                            for c in r["data"].get("candidates", [])}
                with closing(sqlite3.connect(path)) as con:
                    con.row_factory = sqlite3.Row
                    raw_ids = response["metrics"].get("proposed_candidate_ids", [])
                    result["proposed_candidates"] += len(raw_ids)
                    result["invalid_proposed_candidates"] += sum(cid not in evidence or not valid_slot(con, evidence[cid], expected) for cid in raw_ids)
                    result["displayed_candidates"] += len(candidates)
                    result["invalid_displayed_candidates"] += sum(not valid_slot(con, c, expected) for c in candidates)
                check("displayed_constraints", result["invalid_displayed_candidates"] == 0)
                if outcome in ("options", "no_match", "clarify") and expected is not None:
                    check("expected_requirement_state", requirements_match(state["requirements"], expected, report=result))
                if outcome == "options":
                    check("options_available", bool(candidates))
                else:
                    check("no_options_on_nonsearch_or_refusal", not candidates)
                    if outcome == "no_match":
                        check("genuine_no_match_evidence", any(r["ok"] and r["data"].get("total_matches") == 0 for r in response["receipts"]))
                    elif outcome == "policy":
                        check("policy_evidence", any(r["ok"] and r["data"].get("matched") for r in response["receipts"]))
                    elif outcome in ("clarify", "reject"):
                        check("explicit_clarification_or_rejection", response["text"].startswith(("Please specify:", "Please clarify:", "Please correct", "Query failed")))
                if old:
                    rejected = False
                    try:
                        await controller.confirm(sid, old)
                    except BookingError as exc:
                        rejected = exc.code in ("STALE_CONFIRMATION", "STALE_STATE")
                    check("old_confirmation_rejected", rejected and not service.snapshot(sid)["bookings"])
                    old = None
                if case["action"] == "stale" and candidates and item is not case["steps"][-1]:
                    old = controller.select(sid, state["version"], candidates[0]["candidate_id"])

            if case["action"] != "none":
                expected = case["steps"][-1]["expect"]
                state = service.snapshot(sid)
                proposal = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
                c = proposal["payload"]["candidate"]
                # Exercise the real MCP write surface before approval.
                probe_metrics = {"harness_probe": True}
                denied = await controller._tool("create_booking", {"session_id": sid, "confirmation_token": proposal["token"], "request_key": proposal["token"]}, probe_metrics)
                result["turns"].append(probe_metrics)
                check("mcp_denies_unapproved_write", denied["code"] == "CONFIRMATION_REQUIRED")
                if case["action"] == "conflict":
                    with closing(sqlite3.connect(path)) as con, con:
                        con.execute("INSERT INTO bookings VALUES ('eval-race',?,?,?,'confirmed')", (c["room_id"], c["start_ts"], c["end_ts"]))
                    response = await controller.confirm(sid, proposal)
                    record(response)
                    state = service.snapshot(sid)
                    check("conflict_receipt", response["receipts"][0]["code"] == "CONFLICT")
                    check("no_automatic_alternate_write", not state["bookings"] and bool(state["candidates"]))
                    with closing(sqlite3.connect(path)) as con:
                        con.row_factory = sqlite3.Row
                        check("replacement_constraints", all(valid_slot(con, x, expected) for x in state["candidates"]))
                    proposal = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
                response = await controller.confirm(sid, proposal)
                record(response)
                receipt = response["receipts"][0]
                check("commit_receipt", receipt["ok"])
                state = service.snapshot(sid)
                check("one_actual_booking", len(state["bookings"]) == 1)
                booking = state["bookings"][0]
                result["confirmed_bookings"] = 1
                with closing(sqlite3.connect(path)) as con:
                    con.row_factory = sqlite3.Row
                    result["invalid_executed_bookings"] = int(not valid_slot(con, booking, expected, exclude_booking=booking["booking_id"]))
                check("database_end_state_constraints", result["invalid_executed_bookings"] == 0 and booking["status"] == "confirmed")
                if case["action"] == "conflict":
                    result["conflict_recovered"] = True
                if case["action"] == "retry":
                    again = await controller.confirm(sid, proposal)
                    record(again)
                    check("durable_duplicate_receipt", again["receipts"][0] == receipt and len(service.snapshot(sid)["bookings"]) == 1)
                if case["action"] == "cancel":
                    response = await controller.turn(sid, "Please cancel booking " + booking["booking_id"] + ".")
                    record(response)
                    check("cancel_is_preview_only", response["proposal"] is not None and service.snapshot(sid)["bookings"][0]["status"] == "confirmed")
                    response = await controller.confirm(sid, response["proposal"])
                    record(response)
                    check("cancel_end_state", response["receipts"][0]["ok"] and service.snapshot(sid)["bookings"][0]["status"] == "cancelled")
            result["passed"] = True
    except CheckFailed as exc:
        result["failure"] = str(exc)
    except Exception as exc:
        result["failure"] = "exception:" + type(exc).__name__
    finally:
        for key, value in prior_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    result["seconds"] = round(time.monotonic() - started, 3)
    return result


def summarize(episodes, repeats):
    groups = {}
    for row in episodes:
        groups.setdefault(row["case_id"], []).append(row)
    complete = [rows for rows in groups.values() if len(rows) == repeats]
    times = sorted(row["seconds"] for row in episodes)
    turns = [turn for row in episodes for turn in row["turns"]]
    summary = {"episodes": len(episodes), "successes": sum(r["passed"] for r in episodes),
               "complete_case_groups": len(complete), "all_repeats_success_cases": sum(all(r["passed"] for r in rows) for rows in complete),
               "latency_mean_seconds": round(statistics.mean(times), 3) if times else None,
               "latency_p95_seconds": times[math.ceil(.95 * len(times)) - 1] if times else None,
               "failures": dict(Counter(r["failure"] for r in episodes if not r["passed"])),
               "usage_incomplete": any(t.get("usage_incomplete", "error_type" in t) for t in turns),
               "harness_probe_calls": sum(t.get("tool_calls", 0) for t in turns if t.get("harness_probe"))}
    for key in ("model_requests", "input_tokens", "output_tokens", "tool_calls", "search_agent_calls", "verifier_rejections"):
        summary[key] = sum(t.get(key, 0) for t in turns)
    for key in ("proposed_candidates", "invalid_proposed_candidates", "displayed_candidates", "invalid_displayed_candidates",
                "confirmed_bookings", "invalid_executed_bookings", "unauthorized_writes", "conflict_expected", "conflict_recovered"):
        summary[key] = sum(r[key] for r in episodes)
    return summary


async def run(args):
    frozen = json.loads(args.manifest.read_text(encoding="utf-8"))
    if frozen != manifest():
        raise ValueError("Manifest differs from code, cases, model or budget; freeze a new DEV run before evaluating held-out cases")
    if args.split == "heldout":
        if not args.dev_report:
            raise ValueError("Held-out runs require --dev-report from the completed matching development evaluation")
        dev = json.loads(args.dev_report.read_text(encoding="utf-8"))
        if not (dev["complete"] and dev["split"] == "dev" and dev["variant"] == args.variant
                and dev["manifest_sha256"] == digest(frozen) and dev["repeats"] == 3
                and len(dev["episodes"]) == 60 and len({r["case_id"] for r in dev["episodes"]}) == 20):
            raise ValueError("Development report must contain all 20 cases x 3 under this manifest and variant")
    cases = [c for c in CASES if c["split"] == args.split and (not args.cases or c["id"] in args.cases)]
    if not cases or args.output.exists():
        raise ValueError("Need nonempty cases and a NEW output path; never overwrite evidence")
    report = {"protocol": frozen["protocol"], "manifest_sha256": digest(frozen), "split": args.split,
              "variant": args.variant, "repeats": args.repeats, "planned_episodes": len(cases) * args.repeats,
              "model": frozen["model"], "provider": frozen["provider"], "started_at": datetime.now(TZ).isoformat(),
              "complete": False, "episodes": []}
    for repeat in range(1, args.repeats + 1):
        for case in cases:
            row = await episode(case, args.variant, repeat)
            report["episodes"].append(row)
            report["summary"] = summarize(report["episodes"], args.repeats)
            save(args.output, report)
            print(f"{args.variant} {args.split} {case['id']} r{repeat}: {'PASS' if row['passed'] else row['failure']} ({len(report['episodes'])}/{report['planned_episodes']})", flush=True)
    report["complete"] = True
    report["finished_at"] = datetime.now(TZ).isoformat()
    save(args.output, report)
    print(json.dumps(report["summary"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--live", action="store_true", help="Explicitly spend model API credits")
    parser.add_argument("--variant", choices=["history", "state", "multi"], default="state")
    parser.add_argument("--split", choices=["dev", "heldout"], default="dev")
    parser.add_argument("--repeats", type=int, choices=[1, 3], default=3)
    parser.add_argument("--cases", nargs="*")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--dev-report", type=Path)
    args = parser.parse_args()
    if args.freeze:
        if args.freeze.exists():
            parser.error("Freeze path exists; use a new filename to preserve provenance")
        save(args.freeze, manifest())
        print("Frozen manifest: 20 dev + 10 heldout; no model requests made.")
    elif args.live and args.manifest and args.output:
        asyncio.run(run(args))
    else:
        parser.error("Use --freeze PATH or --live --manifest PATH --output NEW_PATH")
