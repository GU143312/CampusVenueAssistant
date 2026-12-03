"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652)."""
import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from types import SimpleNamespace

import pytest

from agent_layer import dialogue
from agent_layer.dialogue import Interpretation, RequirementValues
from app.booking_controller import BookingController
from app.credentials import Settings
from domain.booking_service import BookingError, BookingService
from domain.query_service import QueryService, TZ
from evals.cases import CASES
from scripts.evaluate_booking import requirements_match, summarize, valid_slot


def test_fixed_nonoverlapping_manifest():
    assert len(CASES) == len({c["id"] for c in CASES}) == 30
    assert sum(c["split"] == "dev" for c in CASES) == 20
    assert sum(c["split"] == "heldout" for c in CASES) == 10
    for c in CASES:
        assert c["steps"] and c["action"] in ("book", "stale", "conflict", "retry", "cancel", "none")


@pytest.mark.parametrize("history_only", [True, False])
def test_history_baseline_cannot_read_structured_state(monkeypatch, history_only):
    observed = {}

    async def run(agent, prompt, **kwargs):
        observed.update(json.loads(prompt))
        return SimpleNamespace(final_output=Interpretation(action="search", changed_fields=["participants"],
                               values=RequirementValues(participants=12)),
                               context_wrapper=SimpleNamespace(usage=SimpleNamespace(requests=1, input_tokens=8, output_tokens=4)))

    monkeypatch.setattr(dialogue, "resolve_settings", lambda: Settings("dummy-not-a-real-key", "test-model", "deepseek"))
    monkeypatch.setattr(dialogue.Runner, "run", run)
    state = {"requirements": {"participants": 6, "required_building": "B"},
             "history": [{"role": "user", "content": "Change to 12"}]}
    parsed, metrics = asyncio.run(dialogue.interpret("Change to 12", state, history_only=history_only))
    assert ("requirements" in observed) is not history_only
    assert observed["recent_dialogue"] == state["history"]
    assert metrics["model_requests"] == 1
    assert parsed.patch()["participants"] == 12
    assert ("required_building" in parsed.patch()) is history_only


@pytest.mark.parametrize("variant", ["history", "state", "multi"])
def test_variants_share_confirmation_and_verifier(db, request_data, variant):
    service = BookingService(db, datetime(2026, 10, 20, 9, tzinfo=TZ))
    service.initialize()
    queries = QueryService(db, service.now)
    req = {k: v for k, v in request_data.items() if k != "limit"}
    calls = []

    async def parser(message, state):
        return Interpretation(action="search", changed_fields=list(req), values=RequirementValues(**req)), {"model_requests": 0}

    async def caller(name, args, **kwargs):
        calls.append(name)
        if name == "search_policies":
            return queries.policies(**args)
        if name == "search_available_rooms":
            return queries.search(args["request"])
        return service.execute(args["session_id"], args["confirmation_token"], args["request_key"], "create")

    async def ranker(requirements, policies, receipt):
        assert "session_id" not in requirements and "history" not in requirements
        assert policies["data"]["matched"]
        return [{"candidate_id": receipt["data"]["candidates"][0]["candidate_id"], "capacity": 999}], {"search_agent_calls": 1}

    controller = BookingController(service, parser, caller, variant=variant, ranker=ranker)
    sid = service.new_session()

    async def run():
        response = await controller.turn(sid, "Test requirements")
        state = service.snapshot(sid)
        assert state["candidates"] and state["candidates"][0]["capacity"] != 999
        assert not state["bookings"]
        assert response["metrics"].get("search_agent_calls", 0) == (variant == "multi")
        proposal = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
        assert service.execute(sid, proposal["token"], proposal["token"], "create")["code"] == "CONFIRMATION_REQUIRED"
        result = await controller.confirm(sid, proposal)
        assert result["receipts"][0]["ok"] and len(service.snapshot(sid)["bookings"]) == 1
        assert calls == ["search_policies", "search_available_rooms", "create_booking"]
    asyncio.run(run())


def test_rejected_agent_candidates_are_not_no_availability(db, request_data):
    service = BookingService(db, datetime(2026, 10, 20, 9, tzinfo=TZ))
    service.initialize()
    sid = service.new_session()
    state = service.begin_turn(sid, "Test")
    service.update_requirements(sid, state["version"], {k: v for k, v in request_data.items() if k != "limit"})
    query = QueryService(db, service.now)

    async def caller(name, args, **kwargs):
        return query.policies(**args) if name == "search_policies" else query.search(args["request"])

    async def ranker(*args):
        return [{"candidate_id": "fabricated"}], {"search_agent_calls": 1}

    metrics = {}
    controller = BookingController(service, caller=caller, variant="multi", ranker=ranker)
    with pytest.raises(BookingError) as exc:
        asyncio.run(controller.query(sid, state["version"], metrics))
    assert exc.value.code == "CANDIDATES_REJECTED"
    assert metrics["verifier_rejections"] == 1
    assert not service.snapshot(sid)["candidates"]


def test_independent_oracle_rejects_silently_relaxed_requirements(tmp_path):
    from datetime import date
    from scripts.seed import seed
    from evals.cases import BASE
    path = tmp_path / "eval.sqlite"
    seed(path, date(2026, 12, 3))
    candidates = QueryService(path, datetime(2026, 12, 3, 9, tzinfo=TZ)).search(BASE)["data"]["candidates"]
    with closing(sqlite3.connect(path)) as con:
        con.row_factory = sqlite3.Row
        assert all(valid_slot(con, c, BASE) for c in candidates)
        assert not any(valid_slot(con, c, BASE | {"participants": 100}) for c in candidates)
        assert not valid_slot(con, candidates[0], None)
    assert not requirements_match(BASE, BASE | {"participants": 12})


def test_all_three_requires_three_actual_successes():
    base = dict(case_id="x", turns=[], seconds=1, proposed_candidates=0, invalid_proposed_candidates=0,
                displayed_candidates=0, invalid_displayed_candidates=0, confirmed_bookings=0,
                invalid_executed_bookings=0, unauthorized_writes=0, conflict_expected=False, conflict_recovered=False)
    rows = [base | {"passed": True}, base | {"passed": False, "failure": "expected_requirement_state"}]
    assert summarize(rows, 3)["complete_case_groups"] == 0
    result = summarize(rows + [base | {"passed": True}], 3)
    assert result["successes"] == 2 and result["complete_case_groups"] == 1
    assert result["all_repeats_success_cases"] == 0


def test_report_generation_rejects_duplicate_or_tampered_evidence(tmp_path):
    from scripts.evaluate_booking import digest
    from scripts.summarize_evaluation import build
    frozen = {"provider": "test", "model": "test", "clock": "2026-12-03T09:00:00+08:00"}
    (tmp_path / "manifest.json").write_text(json.dumps(frozen), encoding="utf-8")
    base = dict(turns=[], seconds=1, passed=True, proposed_candidates=0, invalid_proposed_candidates=0,
                displayed_candidates=0, invalid_displayed_candidates=0, confirmed_bookings=0,
                invalid_executed_bookings=0, unauthorized_writes=0, conflict_expected=False, conflict_recovered=False)
    for split in ("dev", "heldout"):
        for variant in ("history", "state", "multi"):
            episodes = [base | {"case_id": c["id"], "repeat": rep} for c in CASES if c["split"] == split for rep in (1, 2, 3)]
            report = {"complete": True, "split": split, "variant": variant, "manifest_sha256": digest(frozen),
                      "repeats": 3, "episodes": episodes, "summary": summarize(episodes, 3)}
            (tmp_path / f"{split}-{variant}.json").write_text(json.dumps(report), encoding="utf-8")
    assert len(build(tmp_path)) == 6
    path = tmp_path / "heldout-state.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report["episodes"][-1] = report["episodes"][0]
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        build(tmp_path)
