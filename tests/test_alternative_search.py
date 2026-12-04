"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).

Boundary, safety, SDK handoff, UI callback, and 8-case offline acceptance tests
for Task Package 1 (alternative search & zero-match diagnosis).
"""
import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_layer import alternative_search as alt_mod
from agent_layer.alternative_search import (
    ALT_BUDGET,
    AltDiagnosticHooks,
    AltInterpretation,
    AlternativePatchValues,
    AlternativeProposal,
    AlternativeSearchOutput,
    ReadOnlyToolSession,
)
from agent_layer.dialogue import RequirementValues
from app.booking_controller import BookingController
from app.booking_ui import build_ui
from app.credentials import Settings
from app.mcp_client import READONLY_TOOLS, call_readonly_tool
from domain.booking_service import BookingError, BookingService
from domain.query_service import QueryService, TZ
from scripts.evaluate_alternatives import DEFAULT_CASES, episode, summarize_alternatives
from scripts.seed import seed


@pytest.fixture
def alt_env(tmp_path, monkeypatch):
    path = tmp_path / "alt.sqlite"
    seed(path, date(2026, 12, 3))
    now = datetime.fromisoformat("2026-12-03T09:00:00+08:00")
    monkeypatch.setenv("CAMPUS_DB", str(path))
    monkeypatch.setenv("CAMPUS_NOW", "2026-12-03T09:00:00+08:00")
    service = BookingService(path, now)
    service.initialize()
    return path, service


def _d01_request():
    return {
        "date_local": "2026-12-04",
        "earliest_start": "14:00",
        "latest_end": "15:00",
        "duration_minutes": 60,
        "participants": 7,
        "required_equipment": ["projector", "whiteboard"],
        "required_building": "B",
    }


def test_readonly_tool_boundary_blocks_write_tools_and_controller_routes_booking_flag(alt_env):
    _, service = alt_env
    queries = QueryService(service.path, service.now)
    observed = []

    async def spy_caller(name, args, **kwargs):
        observed.append((name, kwargs.get("booking")))
        if name == "search_policies":
            return queries.policies(**args)
        if name == "search_available_rooms":
            return queries.search(args["request"])
        if name == "get_room_schedule":
            return queries.schedule(**args)
        return service.execute(args["session_id"], args["confirmation_token"], args["request_key"], "create")

    with pytest.raises(PermissionError):
        asyncio.run(call_readonly_tool("create_booking", {}, caller=spy_caller))
    with pytest.raises(PermissionError):
        asyncio.run(call_readonly_tool("cancel_booking", {}, caller=spy_caller))

    res = asyncio.run(call_readonly_tool("get_room_schedule", {"room_id": "B201", "date_local": "2026-12-04"}, caller=spy_caller))
    assert res["ok"] and observed[-1] == ("get_room_schedule", False)

    req = _d01_request() | {"earliest_start": "15:30", "latest_end": "16:30"}

    async def parser(msg, state):
        return AltInterpretation(action="search", changed_fields=list(req), values=RequirementValues(**req)), {"model_requests": 0}

    controller = BookingController(service, parser=parser, caller=spy_caller, variant="single_alt")
    sid = service.new_session()

    async def run():
        await controller.turn(sid, "Book B201")
        state = service.snapshot(sid)
        prop = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
        await controller.confirm(sid, prop)

    asyncio.run(run())
    assert ("search_policies", False) in observed
    assert ("search_available_rooms", False) in observed
    assert ("create_booking", True) in observed


def test_readonly_tool_session_enforces_shared_budget_and_real_mcp(alt_env):
    async def run():
        from app.mcp_client import call_tool
        session = ReadOnlyToolSession(call_tool, max_calls=2)
        req = _d01_request() | {"earliest_start": "15:30", "latest_end": "16:30"}
        r1 = json.loads(await session._invoke("search_available_rooms", {"request": req}))
        r2 = json.loads(await session._invoke("get_room_schedule", {"room_id": "B201", "date_local": "2026-12-04"}))
        r3 = json.loads(await session._invoke("search_available_rooms", {"request": req}))
        assert r1["ok"] and r1["data"]["total_matches"] >= 1
        assert r2["ok"] and r2["data"]["room_id"] == "B201"
        assert not r3["ok"] and r3["code"] == "BUDGET_EXCEEDED"
        assert session.calls_used == 2 and session.successes == 2 and session.failures == 0

    asyncio.run(run())


def test_verifier_rejects_fabricated_or_out_of_scope_suggestions(alt_env):
    path, service = alt_env
    req = _d01_request()
    queries = QueryService(path, service.now)
    real_alt_receipt = queries.search(req | {"earliest_start": "15:30", "latest_end": "16:30", "limit": 20})
    real_cid = real_alt_receipt["data"]["candidates"][0]["candidate_id"]
    other_bldg_receipt = queries.search(req | {"required_building": "C", "limit": 20})
    other_cid = other_bldg_receipt["data"]["candidates"][0]["candidate_id"]

    async def parser(msg, state):
        return AltInterpretation(
            action="search",
            changed_fields=list(req),
            values=RequirementValues(**req),
            adjustable_fields=["earliest_start", "latest_end"],
        ), {"model_requests": 0}

    async def bad_advisor(**kwargs):
        return {
            "status": "alternatives_found",
            "diagnosis": "Testing verifier blocks",
            "conflict_reasons": [],
            "alternatives": [
                # 1) Forbidden field participants
                {"changed_fields": ["participants"], "patch": {"participants": 2}, "candidate_ids": [real_cid], "reason": "illegal"},
                # 2) Locked field required_building (user only allowed time)
                {"changed_fields": ["required_building"], "patch": {"required_building": "C"}, "candidate_ids": [other_cid], "reason": "locked"},
                # 3) Fabricated candidate ID
                {"changed_fields": ["earliest_start", "latest_end"], "patch": {"earliest_start": "15:30", "latest_end": "16:30"}, "candidate_ids": ["cand_fake"], "reason": "fake"},
                # 4) Valid one backed by real_alt_receipt
                {"changed_fields": ["earliest_start", "latest_end"], "patch": {"earliest_start": "15:30", "latest_end": "16:30"}, "candidate_ids": [real_cid], "reason": "valid"},
            ],
            "receipts": [real_alt_receipt, other_bldg_receipt],
            "alt_tool_failures": 0,
            "alt_tool_successes": 2,
            "metrics": {"model_requests": 1, "tool_calls": 2},
        }

    controller = BookingController(service, parser=parser, variant="multi_alt", advisor=bad_advisor)
    controller.suggestions.initialize()
    sid = service.new_session()
    res = asyncio.run(controller.turn(sid, "Find Building B"))
    assert res["metrics"]["suggestion_verifier_rejections"] == 3
    assert len(res["suggestions"]) == 1
    assert res["suggestions"][0]["candidate_ids"] == [real_cid]
    assert res["suggestions"][0]["patch"] == {"earliest_start": "15:30", "latest_end": "16:30"}
    assert res["suggestions"][0]["hard_constraint_modified"] is True
    assert service.snapshot(sid)["requirements"]["earliest_start"] == "14:00"
    assert service.snapshot(sid)["bookings"] == []


def test_apply_invalidates_old_proposal_and_writes_zero_bookings(alt_env):
    path, service = alt_env
    req_ok = _d01_request() | {"earliest_start": "15:30", "latest_end": "16:30"}
    req_zero = _d01_request()
    queries = QueryService(path, service.now)
    alt_receipt = queries.search(req_ok | {"limit": 20})
    alt_cid = alt_receipt["data"]["candidates"][0]["candidate_id"]

    replies = [
        AltInterpretation(action="search", changed_fields=list(req_ok), values=RequirementValues(**req_ok)),
        AltInterpretation(action="search", changed_fields=["earliest_start", "latest_end"],
                          values=RequirementValues(earliest_start="14:00", latest_end="15:00"),
                          adjustable_fields=["earliest_start", "latest_end"]),
    ]

    async def parser(msg, state):
        return replies.pop(0), {"model_requests": 0}

    async def advisor(**kwargs):
        return {
            "status": "alternatives_found",
            "diagnosis": "B201 busy 14:00-15:30",
            "conflict_reasons": ["no_free_future_slot_in_window"],
            "alternatives": [{
                "changed_fields": ["earliest_start", "latest_end"],
                "patch": {"earliest_start": "15:30", "latest_end": "16:30"},
                "candidate_ids": [alt_cid],
                "reason": "B201 free at 15:30",
            }],
            "receipts": [alt_receipt],
            "alt_tool_failures": 0,
            "alt_tool_successes": 1,
            "metrics": {"model_requests": 1, "tool_calls": 1},
        }

    controller = BookingController(service, parser=parser, variant="single_alt", advisor=advisor)
    controller.suggestions.initialize()
    sid = service.new_session()

    async def run():
        await controller.turn(sid, "Book 15:30-16:30")
        s1 = service.snapshot(sid)
        old_proposal = controller.select(sid, s1["version"], s1["candidates"][0]["candidate_id"])
        r2 = await controller.turn(sid, "Actually 14:00-15:00")
        sug = r2["suggestions"][0]
        applied = await controller.apply_suggestion(sid, sug["version"], sug["suggestion_id"])
        assert applied["version"] == sug["version"] + 1
        assert service.snapshot(sid)["bookings"] == []
        assert not controller.suggestions.active_for_session(sid)
        with pytest.raises(BookingError):
            await controller.confirm(sid, old_proposal)
        assert service.snapshot(sid)["bookings"] == []

    asyncio.run(run())


def test_single_vs_delegated_sdk_runners_context_isolation_and_hooks(alt_env, monkeypatch):
    path, service = alt_env
    req = _d01_request()
    queries = QueryService(path, service.now)
    policies = queries.policies("duration opening capacity eligibility conflict", top_k=5)
    zero_receipt = queries.search(req)
    alt_receipt = queries.search(req | {"earliest_start": "15:30", "latest_end": "16:30", "limit": 20})
    cid = alt_receipt["data"]["candidates"][0]["candidate_id"]
    observed_prompts = {}

    async def fake_caller(name, args, **kwargs):
        return queries.search(args["request"]) if name == "search_available_rooms" else queries.policies(**args)

    async def fake_runner_run(starting_agent=None, input=None, **kwargs):
        from agents.tool_context import ToolContext
        agent = starting_agent
        observed_prompts[agent.name] = json.loads(input)
        # Exercise real @function_tool execution through ReadOnlyToolSession!
        search_tool = next(t for t in agent.tools if t.name == "search_available_rooms")
        args_json = json.dumps(req | {"earliest_start": "15:30", "latest_end": "16:30", "limit": 20})
        await search_tool.on_invoke_tool(
            ToolContext(context=None, tool_name=search_tool.name, tool_call_id="t1", tool_arguments=args_json),
            args_json,
        )
        out = AlternativeSearchOutput(
            status="alternatives_found",
            diagnosis="B201 busy at 14:00-15:00, free at 15:30-16:30",
            conflict_reasons=["no_free_future_slot_in_window"],
            alternatives=[AlternativeProposal(
                changed_fields=["earliest_start", "latest_end"],
                values=AlternativePatchValues(earliest_start="15:30", latest_end="16:30"),
                candidate_ids=[cid],
                reason="B201 free at 15:30-16:30",
            )],
        )
        return SimpleNamespace(
            final_output=out,
            context_wrapper=SimpleNamespace(usage=SimpleNamespace(requests=2, input_tokens=120, output_tokens=45)),
        )

    monkeypatch.setattr(alt_mod, "resolve_settings", lambda: Settings("dummy-test-key", "deepseek-flash", "deepseek"))
    monkeypatch.setattr(alt_mod.Runner, "run", fake_runner_run)
    # Agent.as_tool imports Runner from agents.run lazily or uses agents.Runner; patch agents.Runner.run too.
    import agents.run as agents_run_mod
    monkeypatch.setattr(agents_run_mod.Runner, "run", fake_runner_run)

    state = {"history": [{"role": "user", "content": "SECRET_HISTORY_TOKEN"}], "requirements": req}
    single_res = asyncio.run(alt_mod.run_single_coordinator_alternatives(
        req, ["earliest_start", "latest_end"], policies, zero_receipt, state, caller=fake_caller
    ))
    multi_res = asyncio.run(alt_mod.run_delegated_search_alternatives(
        req, ["earliest_start", "latest_end"], policies, zero_receipt, caller=fake_caller
    ))

    assert "recent_dialogue" in observed_prompts["VenueCoordinatorAlternatives"]
    assert "recent_dialogue" not in observed_prompts["VenueSearch"]
    assert "SECRET_HISTORY_TOKEN" not in json.dumps(observed_prompts["VenueSearch"])
    assert single_res["metrics"]["tool_calls"] == 1 and multi_res["metrics"]["tool_calls"] == 1
    assert single_res["metrics"]["search_agent_calls"] == 0 and multi_res["metrics"]["search_agent_calls"] == 1
    assert single_res["alternatives"][0]["candidate_ids"] == [cid]
    assert multi_res["alternatives"][0]["candidate_ids"] == [cid]


def test_alt_diagnostic_hooks_marks_tool_call_turns():
    hooks = AltDiagnosticHooks()
    tool_resp = SimpleNamespace(
        usage=SimpleNamespace(input_tokens=30, output_tokens=15, output_tokens_details=SimpleNamespace(reasoning_tokens=0)),
        output=[SimpleNamespace(type="function_call", name="search_available_rooms", arguments="{}")],
    )
    asyncio.run(hooks.on_llm_end(None, SimpleNamespace(output_type=AlternativeSearchOutput), tool_resp))
    row = hooks.metrics()["model_diagnostics"][0]
    assert row["json_status"] == "tool_call" and row["input_tokens"] == 30 and row["output_tokens"] == 15

    schema = alt_mod.CleanJsonOutputSchema(AlternativeSearchOutput)
    fenced = 'Here is the result:\n```json\n{"status":"no_feasible_alternative","diagnosis":"' + ('x' * 500) + '","conflict_reasons":["capacity"],"alternatives":[]}\n```'
    parsed = schema.validate_json(fenced)
    assert parsed.status == "no_feasible_alternative" and len(parsed.diagnosis) == 500


def test_offline_dev_acceptance_suite_passes_all_8_cases_both_arms():
    cases = json.loads(DEFAULT_CASES.read_text(encoding="utf-8-sig"))
    assert len(cases) == 8
    episodes = []
    for variant in ("single_alt", "multi_alt"):
        for case in cases:
            row = asyncio.run(episode(case, variant, 1, live=False))
            assert row["passed"], f"{variant} {case['id']} failed: {row.get('failure')}"
            episodes.append(row)
        summary = summarize_alternatives([e for e in episodes if e["variant"] == variant], 1)
        assert summary["successes"] == 8 and summary["episodes"] == 8
        assert summary["unauthorized_change_episodes"] == 0
        assert summary["unauthorized_writes"] == 0
        assert summary["conflict_recovered"] == 1 and summary["conflict_expected"] == 1
        assert summary["feasible_suggestions"] == summary["displayed_suggestions"] and summary["displayed_suggestions"] >= 4
        assert summary["missed_suggestion_episodes"] == 0


def test_booking_ui_apply_suggestion_callback_updates_version_without_booking(alt_env):
    path, service = alt_env
    req = _d01_request()
    queries = QueryService(path, service.now)
    alt_receipt = queries.search(req | {"earliest_start": "15:30", "latest_end": "16:30", "limit": 20})
    cid = alt_receipt["data"]["candidates"][0]["candidate_id"]

    async def parser(msg, state):
        return AltInterpretation(
            action="search", changed_fields=list(req), values=RequirementValues(**req),
            adjustable_fields=["earliest_start", "latest_end"],
        ), {"model_requests": 0}

    async def advisor(**kwargs):
        return {
            "status": "alternatives_found",
            "diagnosis": "B201 busy 14:00-15:00",
            "conflict_reasons": [],
            "alternatives": [{
                "changed_fields": ["earliest_start", "latest_end"],
                "patch": {"earliest_start": "15:30", "latest_end": "16:30"},
                "candidate_ids": [cid],
                "reason": "15:30 works",
            }],
            "receipts": [alt_receipt],
            "alt_tool_failures": 0,
            "alt_tool_successes": 1,
            "metrics": {"model_requests": 0, "tool_calls": 1},
        }

    controller = BookingController(service, parser=parser, variant="multi_alt", advisor=advisor)
    demo = build_ui(controller, offline_test=True)
    # Locate the send and apply_adj callbacks cleanly from Gradio blocks fns.
    fns = {fn.fn.__name__: fn.fn for fn in demo.fns.values() if getattr(fn, "fn", None)}
    sid, _, _, _, _, _, _, _, _ = fns["start"]()
    send_out = asyncio.run(fns["send"]("Find B room", sid))
    version1 = send_out[3]
    sug_dropdown = send_out[6]
    sug_id = sug_dropdown.choices[0][1]

    apply_out = asyncio.run(fns["apply_adj"](sug_id, sid, version1))
    public_after = apply_out[5]
    version2 = apply_out[6]
    assert version2 == version1 + 1
    assert public_after["requirements"]["earliest_start"] == "15:30"
    assert public_after["candidates"] and not public_after["bookings"] and not public_after["suggestions"]


def test_summarize_alternatives_validates_and_rejects_tampering(tmp_path):
    from scripts.evaluate_booking import digest
    from scripts.summarize_alternatives import build

    cases = json.loads(DEFAULT_CASES.read_text(encoding="utf-8-sig"))
    frozen = {
        "protocol": "campus-alt-eval-v1",
        "cases_path": "evals/alternative_acceptance/dev.json",
        "cases_sha256": "abc1234567890def",
        "provider": "deepseek",
        "model": "deepseek-flash",
        "clock": "2026-12-03T09:00:00+08:00",
    }
    (tmp_path / "manifest.json").write_text(json.dumps(frozen), encoding="utf-8")
    episodes = []
    for rep in (1, 2, 3):
        for c in cases:
            for v in ("single_alt", "multi_alt"):
                episodes.append({
                    "case_id": c["id"],
                    "action": c["action"],
                    "variant": v,
                    "repeat": rep,
                    "mode": "live",
                    "passed": True,
                    "turns": [{"model_requests": 2, "input_tokens": 100, "output_tokens": 20, "tool_calls": 3, "tool_trace": []}],
                    "displayed_suggestions": 1 if c["witness_patch"] else 0,
                    "feasible_suggestions": 1 if c["witness_patch"] else 0,
                    "missed_suggestion": False,
                    "unauthorized_change": False,
                    "unauthorized_writes": 0,
                    "conflict_expected": c["action"] == "race",
                    "conflict_recovered": c["action"] == "race",
                    "conflict_not_reached": False,
                    "seconds": 2.0,
                })
    summaries = {
        v: summarize_alternatives([e for e in episodes if e["variant"] == v], 3)
        for v in ("single_alt", "multi_alt")
    }
    report = {
        "complete": True,
        "mode": "live",
        "manifest_sha256": digest(frozen),
        "variants": ["single_alt", "multi_alt"],
        "repeats": 3,
        "episodes": episodes,
        "summaries": summaries,
    }
    comp_path = tmp_path / "dev-comparison.json"
    comp_path.write_text(json.dumps(report), encoding="utf-8")
    rows = build(tmp_path)
    assert len(rows) == 2 and (tmp_path / "REPORT.md").is_file() and (tmp_path / "summary.csv").is_file()

    # Duplicate/missing triple must be rejected.
    report["episodes"][-1] = report["episodes"][0]
    comp_path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="Incomplete"):
        build(tmp_path)


def test_heldout_runner_classifies_orig_fault_and_guards_sha256(alt_env, tmp_path):
    from evals.alternative_acceptance.run_heldout import classify_case_for_runner, main_async, run_heldout_episode

    path, service = alt_env
    qs = QueryService(path, service.now)
    cases = json.loads(DEFAULT_CASES.read_text(encoding="utf-8-sig"))
    by_id = {c["id"]: c for c in cases}

    # Rename D06 -> H03 to simulate a private held-out original-query fault case.
    synthetic_h03 = dict(by_id["D06"]) | {"id": "H03"}
    classified_fault = classify_case_for_runner(synthetic_h03, qs)
    assert classified_fault.get("_orig_fault") is True
    row = asyncio.run(run_heldout_episode(classified_fault, "single_alt", 1, live=False))
    assert row["passed"] and row["case_id"] == "H03"

    # Genuine unfixable stop case (D03) must NOT be misclassified as orig_fault.
    classified_unfixable = classify_case_for_runner(dict(by_id["D03"]) | {"id": "H02"}, qs)
    assert "_orig_fault" not in classified_unfixable

    # Unregistered case file must be rejected unless --allow-unregistered-cases is explicit.
    args = SimpleNamespace(
        cases=DEFAULT_CASES,
        manifest=Path("evals/results/2026-12-04-alt-dev/manifest.json"),
        repeats=1,
        live=False,
        allow_unregistered_cases=False,
        output_dir=tmp_path / "out",
    )
    with pytest.raises(ValueError, match="SHA-256"):
        asyncio.run(main_async(args))

