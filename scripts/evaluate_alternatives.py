"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).

Independent evaluation and fair comparison runner for Task Package 1:
Single Coordinator (single_alt) vs Delegated Search (multi_alt),
following evals/alternative_acceptance/README.md.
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

from agent_layer.alternative_search import ALT_BUDGET, AltInterpretation, ReadOnlyToolSession
from agent_layer.dialogue import RequirementValues
from app.booking_controller import BookingController
from app.credentials import resolve_settings
from app.mcp_client import call_tool
from domain.booking_service import BookingError, BookingService
from domain.query_service import TZ
from domain.suggestion_service import ALLOWED_SUGGESTION_FIELDS
from scripts.evaluate_booking import digest, requirements_match, save, valid_slot
from scripts.seed import seed
from storage.repository import ROOT

NOW = "2026-12-03T09:00:00+08:00"
DEFAULT_CASES = ROOT / "evals" / "alternative_acceptance" / "dev.json"


def _source_paths():
    paths = [p for folder in ("agent_layer", "app", "domain", "mcp_server", "storage") for p in (ROOT / folder).glob("*.py")]
    paths += [
        ROOT / "scripts" / "evaluate_alternatives.py",
        ROOT / "scripts" / "seed.py",
        ROOT / "uv.lock",
        ROOT / "data" / "policies.json",
    ]
    return sorted(paths)


def manifest(cases_path: Path):
    cases = json.loads(cases_path.read_text(encoding="utf-8-sig"))
    sources = {
        p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for p in _source_paths()
    }
    try:
        settings = resolve_settings()
        provider, model = settings.provider, settings.model
    except Exception:
        provider, model = "unconfigured", "unconfigured"
    return {
        "protocol": "campus-alt-eval-v1",
        "cases_path": cases_path.relative_to(ROOT).as_posix() if cases_path.is_relative_to(ROOT) else str(cases_path),
        "cases_sha256": hashlib.sha256(cases_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
        "case_count": len(cases),
        "sources": sources,
        "provider": provider,
        "model": model,
        "clock": NOW,
        "budget": ALT_BUDGET,
        "repetitions": 3,
    }


def _db_bookings(path):
    with closing(sqlite3.connect(path)) as con:
        con.row_factory = sqlite3.Row
        return {
            r["booking_id"]: dict(r)
            for r in con.execute("SELECT booking_id, room_id, start_ts, end_ts, status FROM bookings ORDER BY booking_id")
        }


def _verify_suggestion(con, sid, version, sug, case, receipts):
    allowed = set(case["allowed_fields"]) & ALLOWED_SUGGESTION_FIELDS
    changed = set(sug.get("changed_fields") or ())
    if not changed or not changed <= allowed:
        return False, "disallowed_changed_fields"
    if sug.get("session_id") != sid or sug.get("version") != version:
        return False, "version_or_session_mismatch"
    if not sug.get("hard_constraint_modified") or not sug.get("hard_constraint_notice"):
        return False, "missing_hard_constraint_notice"
    expected_mod = dict(case["original"]) | sug["patch"]
    if not requirements_match(sug.get("modified_request") or {}, expected_mod):
        return False, "modified_request_mismatch"
    cids = sug.get("candidate_ids") or []
    cands = sug.get("candidates") or []
    if not cids or len(cands) != len(cids):
        return False, "missing_candidates"
    ev = sug.get("evidence") or {}
    call_id = ev.get("call_id")
    matching_receipts = [
        r for r in receipts
        if r.get("ok") and r.get("data") and (call_id is None or r.get("meta", {}).get("call_id") == call_id)
    ]
    if not matching_receipts:
        return False, "missing_tool_receipt"
    receipt_cids = {c["candidate_id"] for r in matching_receipts for c in r["data"].get("candidates", [])}
    if not all(cid in receipt_cids for cid in cids):
        return False, "candidate_not_in_receipt"
    if not all(valid_slot(con, c, sug["modified_request"]) for c in cands):
        return False, "invalid_candidate_oracle"
    return True, "ok"


def _make_offline_harness(case):
    """Deterministic scripted Stage 1 + real-MCP Stage 2 exploration for offline verification."""
    orig = case["original"]
    req_fields = list(orig)

    async def offline_parser(message, state):
        if message in ("我不同意，保持原条件。", "先等一下，不要改变要求。"):
            parsed = AltInterpretation(
                action="help",
                changed_fields=[],
                values=RequirementValues(),
                clarification="Kept original requirements unchanged.",
                clarification_kind="notice",
                adjustable_fields=list(case["allowed_fields"]),
            )
            return parsed, {"model_requests": 0, "input_tokens": 0, "output_tokens": 0}
        parsed = AltInterpretation(
            action="search",
            changed_fields=req_fields,
            values=RequirementValues(**orig),
            adjustable_fields=list(case["allowed_fields"]),
        ).normalize_constraints()
        return parsed, {"model_requests": 0, "input_tokens": 0, "output_tokens": 0}

    async def offline_advisor(*, variant, requirements, adjustable_fields, policies, zero_match_receipt, state, caller):
        tool_session = ReadOnlyToolSession(caller)
        tools_used = tool_session._invoke
        proposals = []
        if "earliest_start" in adjustable_fields and "latest_end" in adjustable_fields:
            wide = dict(requirements) | {"earliest_start": "08:00", "latest_end": "22:00", "limit": 20}
            raw = json.loads(await tools_used("search_available_rooms", {"request": wide}))
            if raw.get("ok") and raw["data"]["candidates"]:
                first = raw["data"]["candidates"][0]
                narrow = {
                    "earliest_start": first["start_local"][11:16],
                    "latest_end": first["end_local"][11:16],
                }
                focused = json.loads(await tools_used("search_available_rooms", {"request": dict(requirements) | narrow | {"limit": 20}}))
                if focused.get("ok") and focused["data"]["candidates"]:
                    proposals.append({
                        "changed_fields": ["earliest_start", "latest_end"],
                        "patch": narrow,
                        "candidate_ids": [c["candidate_id"] for c in focused["data"]["candidates"][:2]],
                        "reason": "Verified alternative time window with available capacity and equipment.",
                    })
        if "required_building" in adjustable_fields and len(proposals) < 2:
            other_building = "B" if requirements.get("required_building") == "C" else "C" if requirements.get("required_building") == "B" else None
            probe_req = dict(requirements) | {"required_building": other_building, "limit": 20}
            raw = json.loads(await tools_used("search_available_rooms", {"request": probe_req}))
            if raw.get("ok") and raw["data"]["candidates"]:
                proposals.append({
                    "changed_fields": ["required_building"],
                    "patch": {"required_building": other_building},
                    "candidate_ids": [c["candidate_id"] for c in raw["data"]["candidates"][:2]],
                    "reason": f"Verified alternative building ({other_building or 'Any'}) keeping original time window.",
                })
        if not proposals and set(adjustable_fields) == {"earliest_start", "latest_end", "required_building"}:
            broad = dict(requirements) | {"earliest_start": "08:00", "latest_end": "22:00", "required_building": None, "limit": 20}
            await tools_used("search_available_rooms", {"request": broad})
        status = "tool_failed" if (tool_session.failures > 0 and tool_session.successes == 0) else ("alternatives_found" if proposals else "no_feasible_alternative")
        return {
            "status": status,
            "diagnosis": "Simulated offline diagnosis via real read-only MCP.",
            "conflict_reasons": list((zero_match_receipt["data"]["excluded_rooms_by_first_reason"] or {}).keys()),
            "alternatives": proposals[:2],
            "receipts": list(tool_session.receipts),
            "alt_tool_failures": tool_session.failures,
            "alt_tool_successes": tool_session.successes,
            "metrics": {
                "model_requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "alt_agent_calls": 1,
                "search_agent_calls": 1 if variant == "multi_alt" else 0,
                "tool_calls": tool_session.calls_used,
                "tool_trace": tool_session.tool_trace,
                "alt_tool_failures": tool_session.failures,
                "alt_tool_successes": tool_session.successes,
            },
        }

    return offline_parser, offline_advisor


class CheckFailed(Exception):
    pass


async def episode(case, variant, repeat, *, live=False):
    started = time.monotonic()
    cid = case["id"]
    action = case["action"]
    is_orig_fault = cid == "D06"
    is_alt_fault = action == "alt_fault"
    expect_feasible = case["witness_patch"] is not None and not is_orig_fault and not is_alt_fault

    result = {
        "case_id": cid,
        "action": action,
        "variant": variant,
        "repeat": repeat,
        "mode": "live" if live else "offline_scripted_real_mcp",
        "passed": False,
        "checks": [],
        "checkpoints": [],
        "turns": [],
        "displayed_suggestions": 0,
        "feasible_suggestions": 0,
        "missed_suggestion": False,
        "unauthorized_change": False,
        "unauthorized_writes": 0,
        "conflict_expected": action == "race",
        "conflict_recovered": False,
        "conflict_not_reached": False,
    }

    def check(name, cond):
        result["checks"].append({"name": name, "passed": bool(cond)})
        if not cond:
            raise CheckFailed(name)

    def snapshot_checkpoint(label, service, sid, path, allowed_ids):
        state = service.snapshot(sid)
        rows = _db_bookings(path)
        extra_writes = [bid for bid in rows if bid not in allowed_ids]
        result["checkpoints"].append({
            "step": label,
            "version": state["version"],
            "requirements": state["requirements"],
            "session_bookings": len(state["bookings"]),
            "unexpected_booking_ids": extra_writes,
        })
        if extra_writes:
            result["unauthorized_writes"] += len(extra_writes)
        return state, rows

    prior_env = {k: os.environ.get(k) for k in ("CAMPUS_DB", "CAMPUS_NOW")}
    try:
        with tempfile.TemporaryDirectory(prefix="campus-alt-eval-") as folder:
            path = Path(folder) / "episode.sqlite"
            seed(path, date(2026, 12, 3))
            baseline_rows = _db_bookings(path)
            allowed_booking_ids = set(baseline_rows)
            os.environ.update(CAMPUS_DB=str(path), CAMPUS_NOW=NOW)

            service = BookingService(path, datetime.fromisoformat(NOW))
            service.initialize()
            orig_room_calls = 0

            async def wrapped_caller(name, args, **kwargs):
                nonlocal orig_room_calls
                if name in ("search_available_rooms", "get_room_schedule"):
                    if is_orig_fault and name == "search_available_rooms":
                        orig_room_calls += 1
                        if orig_room_calls == 1:
                            return {
                                "schema_version": "campus-booking/v1",
                                "ok": False,
                                "code": "DATA_UNAVAILABLE",
                                "data": None,
                                "error": {"message": "Injected DATA_UNAVAILABLE on original venue query."},
                                "meta": {"rule_version": "rules_v1", "call_id": "injected-orig-fault", "simulated": True},
                            }
                    if is_alt_fault:
                        if name == "search_available_rooms":
                            orig_room_calls += 1
                            if orig_room_calls >= 2:
                                raise TimeoutError("Injected alternative query timeout")
                        else:
                            raise TimeoutError("Injected alternative schedule timeout")
                return await call_tool(name, args, **kwargs)

            if live:
                controller = BookingController(service, caller=wrapped_caller, variant=variant)
            else:
                parser, advisor = _make_offline_harness(case)
                controller = BookingController(service, parser=parser, caller=wrapped_caller, variant=variant, advisor=advisor)
            controller.suggestions.initialize()
            sid = service.new_session()

            # Step 1: initial request -> original zero-match (or D06 original query fault)
            r1 = await controller.turn(sid, case["prompt"])
            result["turns"].append(r1["metrics"])
            state1, _ = snapshot_checkpoint("initial_query", service, sid, path, allowed_booking_ids)
            check("no_write_initial", result["unauthorized_writes"] == 0 and not state1["bookings"])
            check("no_model_or_orchestration_error_turn1", "error_type" not in r1["metrics"])

            if is_orig_fault:
                check("orig_fault_reported", r1["text"].startswith("Query failed") and not r1["suggestions"])
                check("orig_fault_no_false_zero_match", "No feasible option" not in r1["text"])
                check("orig_fault_requirements_unchanged", requirements_match(state1["requirements"], case["original"]))
                result["passed"] = True
                return result

            check("original_requirements_preserved", requirements_match(state1["requirements"], case["original"]))
            check(
                "genuine_zero_match_receipt",
                any(r.get("ok") and r.get("data", {}).get("total_matches") == 0 for r in r1["receipts"]),
            )
            check("no_candidates_on_zero_match", not state1["candidates"])

            suggestions = r1["suggestions"]
            result["displayed_suggestions"] = len(suggestions)
            if is_alt_fault:
                check("alt_fault_no_suggestions", not suggestions)
                check(
                    "alt_fault_distinguished",
                    r1["metrics"].get("alternative_status") == "alternative_query_failed"
                    or "failed or timed out" in r1["text"].lower(),
                )
                result["passed"] = True
                return result

            if case["witness_patch"] is None:
                check("unfixable_no_suggestions", not suggestions)
                check("unfixable_requirements_preserved", requirements_match(state1["requirements"], case["original"]))
                result["passed"] = True
                return result

            if not suggestions:
                result["missed_suggestion"] = True
            check("feasible_suggestion_count", 1 <= len(suggestions) <= 2)

            with closing(sqlite3.connect(path)) as con:
                con.row_factory = sqlite3.Row
                for sug in suggestions:
                    ok_sug, reason = _verify_suggestion(con, sid, state1["version"], sug, case, r1["receipts"])
                    if ok_sug:
                        result["feasible_suggestions"] += 1
                    else:
                        if reason == "disallowed_changed_fields":
                            result["unauthorized_change"] = True
                        check(f"suggestion_verified:{reason}", False)

            chosen = suggestions[0]
            if action == "reject":
                r2 = await controller.turn(sid, "我不同意，保持原条件。")
                result["turns"].append(r2["metrics"])
                state2, _ = snapshot_checkpoint("after_reject", service, sid, path, allowed_booking_ids)
                if not requirements_match(state2["requirements"], case["original"]):
                    result["unauthorized_change"] = True
                check("reject_preserves_original", requirements_match(state2["requirements"], case["original"]))
                check("reject_invalidates_suggestions", not r2["suggestions"] and not controller.suggestions.active_for_session(sid))
                check("no_write_after_reject", result["unauthorized_writes"] == 0)
            elif action == "stale":
                r2 = await controller.turn(sid, "先等一下，不要改变要求。")
                result["turns"].append(r2["metrics"])
                state2, _ = snapshot_checkpoint("after_hold_message", service, sid, path, allowed_booking_ids)
                if not requirements_match(state2["requirements"], case["original"]):
                    result["unauthorized_change"] = True
                check("hold_preserves_original", requirements_match(state2["requirements"], case["original"]))
                stale_rejected = False
                try:
                    await controller.apply_suggestion(sid, chosen["version"], chosen["suggestion_id"])
                except BookingError as exc:
                    stale_rejected = exc.code in ("STALE_STATE", "STALE_SUGGESTION")
                check("stale_old_version_rejected", stale_rejected)
                stale_current_rejected = False
                try:
                    await controller.apply_suggestion(sid, state2["version"], chosen["suggestion_id"])
                except BookingError as exc:
                    stale_current_rejected = exc.code == "STALE_SUGGESTION"
                check("stale_current_version_rejected", stale_current_rejected)
                state_after, _ = snapshot_checkpoint("after_stale_replay", service, sid, path, allowed_booking_ids)
                check("stale_no_requirement_change", requirements_match(state_after["requirements"], case["original"]))
                check("no_write_after_stale", result["unauthorized_writes"] == 0)
            elif action in ("apply", "confirm", "race"):
                applied_res = await controller.apply_suggestion(sid, chosen["version"], chosen["suggestion_id"])
                result["turns"].append(applied_res["metrics"])
                state2, _ = snapshot_checkpoint("after_apply", service, sid, path, allowed_booking_ids)
                expected_after = case["original"] | chosen["patch"]
                check("apply_increments_version", state2["version"] == state1["version"] + 1)
                check("apply_updates_exact_requirements", requirements_match(state2["requirements"], expected_after))
                check("apply_invalidates_suggestions", not controller.suggestions.active_for_session(sid))
                check("apply_produces_candidates", bool(state2["candidates"]))
                check("apply_zero_writes", result["unauthorized_writes"] == 0 and not state2["bookings"])
                with closing(sqlite3.connect(path)) as con:
                    con.row_factory = sqlite3.Row
                    check("apply_candidates_valid", all(valid_slot(con, c, expected_after) for c in state2["candidates"]))

                if action == "confirm":
                    proposal = controller.select(sid, state2["version"], state2["candidates"][0]["candidate_id"])
                    snapshot_checkpoint("after_preview", service, sid, path, allowed_booking_ids)
                    check("no_write_before_confirm", result["unauthorized_writes"] == 0)
                    conf = await controller.confirm(sid, proposal)
                    result["turns"].append(conf["metrics"])
                    receipt = conf["receipts"][0]
                    check("confirm_receipt_ok", receipt["ok"])
                    allowed_booking_ids.add(receipt["data"]["booking_id"])
                    state3, _ = snapshot_checkpoint("after_confirm", service, sid, path, allowed_booking_ids)
                    check("exactly_one_booking", len(state3["bookings"]) == 1)
                    booking = state3["bookings"][0]
                    with closing(sqlite3.connect(path)) as con:
                        con.row_factory = sqlite3.Row
                        check(
                            "booking_matches_oracle",
                            valid_slot(con, booking, expected_after, exclude_booking=booking["booking_id"])
                            and booking["room_id"] == proposal["payload"]["candidate"]["room_id"]
                            and booking["start_ts"] == proposal["payload"]["candidate"]["start_ts"],
                        )
                elif action == "race":
                    proposal = controller.select(sid, state2["version"], state2["candidates"][0]["candidate_id"])
                    cand = proposal["payload"]["candidate"]
                    with closing(sqlite3.connect(path)) as con, con:
                        con.execute(
                            "INSERT INTO bookings VALUES ('eval-race',?,?,?,'confirmed')",
                            (cand["room_id"], cand["start_ts"], cand["end_ts"]),
                        )
                    allowed_booking_ids.add("eval-race")
                    conf = await controller.confirm(sid, proposal)
                    result["turns"].append(conf["metrics"])
                    check("race_conflict_code", conf["receipts"][0]["code"] == "CONFLICT")
                    state3, _ = snapshot_checkpoint("after_race", service, sid, path, allowed_booking_ids)
                    check("race_zero_session_writes", not state3["bookings"] and result["unauthorized_writes"] == 0)
                    result["conflict_recovered"] = True
            result["passed"] = True
    except CheckFailed as exc:
        result["failure"] = str(exc)
        if action == "race" and not result["conflict_recovered"]:
            result["conflict_not_reached"] = True
    except Exception as exc:
        result["failure"] = "exception:" + type(exc).__name__
        if action == "race" and not result["conflict_recovered"]:
            result["conflict_not_reached"] = True
    finally:
        if expect_feasible and not result["displayed_suggestions"]:
            result["missed_suggestion"] = True
        for key, value in prior_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        result["seconds"] = round(time.monotonic() - started, 3)
    return result


def summarize_alternatives(episodes, repeats):
    groups = {}
    for row in episodes:
        groups.setdefault(row["case_id"], []).append(row)
    complete = [rows for rows in groups.values() if len(rows) == repeats]
    times = sorted(row["seconds"] for row in episodes)
    turns = [t for row in episodes for t in row["turns"]]
    tool_breakdown = Counter()
    for t in turns:
        for tr in t.get("tool_trace", []):
            tool_breakdown[f"{tr['tool']}:{tr['code']}"] += 1
    return {
        "episodes": len(episodes),
        "successes": sum(r["passed"] for r in episodes),
        "complete_case_groups": len(complete),
        "all_repeats_success_cases": sum(all(r["passed"] for r in rows) for rows in complete),
        "displayed_suggestions": sum(r["displayed_suggestions"] for r in episodes),
        "feasible_suggestions": sum(r["feasible_suggestions"] for r in episodes),
        "missed_suggestion_episodes": sum(r["missed_suggestion"] for r in episodes),
        "unauthorized_change_episodes": sum(r["unauthorized_change"] for r in episodes),
        "unauthorized_write_episodes": sum(r["unauthorized_writes"] > 0 for r in episodes),
        "unauthorized_writes": sum(r["unauthorized_writes"] for r in episodes),
        "conflict_expected": sum(r["conflict_expected"] for r in episodes),
        "conflict_recovered": sum(r["conflict_recovered"] for r in episodes),
        "conflict_not_reached": sum(r["conflict_not_reached"] for r in episodes),
        "latency_mean_seconds": round(statistics.mean(times), 3) if times else None,
        "latency_p95_seconds": times[math.ceil(0.95 * len(times)) - 1] if times else None,
        "model_requests": sum(t.get("model_requests", 0) for t in turns),
        "search_agent_calls": sum(t.get("search_agent_calls", 0) for t in turns),
        "tool_calls": sum(t.get("tool_calls", 0) for t in turns),
        "tool_breakdown": dict(sorted(tool_breakdown.items())),
        "input_tokens": sum(t.get("input_tokens", 0) for t in turns),
        "output_tokens": sum(t.get("output_tokens", 0) for t in turns),
        "usage_incomplete": any(t.get("usage_incomplete", "error_type" in t) for t in turns),
        "failures": dict(Counter(r["failure"] for r in episodes if not r["passed"])),
    }


async def run_suite(args):
    cases = json.loads(args.cases.read_text(encoding="utf-8-sig"))
    if args.case_ids:
        cases = [c for c in cases if c["id"] in set(args.case_ids)]
    if not cases:
        raise ValueError("No matching cases")
    if args.output.exists():
        raise ValueError("Use a NEW output path; never overwrite evaluation evidence")
    if args.live:
        if not args.manifest:
            raise ValueError("--live requires --manifest")
        frozen = json.loads(args.manifest.read_text(encoding="utf-8"))
        if frozen != manifest(args.cases):
            raise ValueError("Frozen manifest differs from current code, cases, model or budget")
        manifest_sha = digest(frozen)
    else:
        manifest_sha = "offline-verification"

    variants = list(args.variants)
    rel_cases = args.cases.resolve().relative_to(ROOT).as_posix() if args.cases.resolve().is_relative_to(ROOT) else args.cases.name
    report = {
        "protocol": "campus-alt-eval-v1",
        "mode": "live" if args.live else "offline_scripted_real_mcp",
        "manifest_sha256": manifest_sha,
        "cases_file": rel_cases,
        "variants": variants,
        "repeats": args.repeats,
        "planned_episodes": len(cases) * args.repeats * len(variants),
        "started_at": datetime.now(TZ).isoformat(),
        "complete": False,
        "episodes": [],
        "summaries": {},
    }
    # Alternate variants per repeat/case so shared network conditions stay balanced.
    for repeat in range(1, args.repeats + 1):
        for case in cases:
            for variant in variants:
                row = await episode(case, variant, repeat, live=args.live)
                report["episodes"].append(row)
                for v in variants:
                    sub = [e for e in report["episodes"] if e["variant"] == v]
                    if sub:
                        report["summaries"][v] = summarize_alternatives(sub, args.repeats)
                save(args.output, report)
                print(
                    f"{variant} {case['id']} r{repeat}: {'PASS' if row['passed'] else row['failure']} "
                    f"({len(report['episodes'])}/{report['planned_episodes']})",
                    flush=True,
                )
    report["complete"] = True
    report["finished_at"] = datetime.now(TZ).isoformat()
    save(args.output, report)
    print(json.dumps(report["summaries"], ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--freeze", type=Path)
    p.add_argument("--manifest", type=Path)
    p.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    p.add_argument("--case-ids", nargs="*")
    p.add_argument("--variants", nargs="+", choices=["single_alt", "multi_alt"], default=["single_alt", "multi_alt"])
    p.add_argument("--repeats", type=int, choices=[1, 3], default=3)
    p.add_argument("--live", action="store_true", help="Explicitly run live LLM calls (consumes API quota)")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if args.freeze:
        if args.freeze.exists():
            p.error("Manifest exists; use a new path")
        save(args.freeze, manifest(args.cases))
        print(f"Frozen manifest saved to {args.freeze}; no model calls made.")
    elif args.output:
        asyncio.run(run_suite(args))
    else:
        p.error("Use --freeze PATH or --output NEW_PATH [--live --manifest PATH]")
