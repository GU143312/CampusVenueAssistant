"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652)."""
import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from types import SimpleNamespace

import pytest

from agent_layer.diagnostics import DiagnosticHooks
from agent_layer.dialogue import Interpretation, RequirementValues
from agent_layer.model_settings import structured_settings
from app.booking_controller import BookingController
from domain.booking_service import BookingError, BookingService
from domain.query_service import QueryService, TZ
from evals.round2_cases import NEW_CASES, REGRESSIONS
from tests.test_diagnostics import response


def test_new_split_and_regressions_are_disjoint():
    assert len(NEW_CASES) == 20 and len({c["id"] for c in NEW_CASES}) == 20
    assert sum(c["split"] == "dev" for c in NEW_CASES) == 12
    assert sum(c["split"] == "heldout" for c in NEW_CASES) == 8
    assert not {c["id"] for c in NEW_CASES} & {c["id"] for c in REGRESSIONS}


def test_bounded_non_thinking_is_provider_specific():
    deepseek = structured_settings("deepseek")
    assert deepseek.reasoning.effort == "none" and deepseek.max_tokens == 1200
    assert structured_settings("openai").reasoning is None


def test_unknown_values_are_preserved_as_blockers_not_silently_dropped():
    parsed = Interpretation(action="search", changed_fields=["required_equipment", "required_building"],
                            values=RequirementValues(required_equipment=["PROJECTOR", "piano"], required_building="D"))
    parsed.normalize_constraints()
    assert parsed.patch()["required_equipment"] == ["projector", "piano"]
    assert set(parsed.unresolved_fields) == {"required_equipment", "required_building"}
    assert parsed.patch()["required_building"] == "D"


def test_provider_incomplete_usage_is_captured_before_sdk_rejection():
    raw = response('', 1200)
    raw.status = "incomplete"
    raw.incomplete_details = SimpleNamespace(reason="max_output_tokens")

    async def create(**kwargs):
        return raw

    client = SimpleNamespace(responses=SimpleNamespace(create=create))
    hooks = DiagnosticHooks()
    hooks.attach(client, Interpretation)
    async def run():
        result = await client.responses.create(model="test")
        assert result is raw  # Instrumentation cannot change provider output.
        await hooks.on_llm_end(None, SimpleNamespace(output_type=Interpretation), result)
    asyncio.run(run())
    metrics = hooks.metrics()
    assert metrics["model_requests"] == 1 and metrics["output_tokens"] == 1200
    assert not metrics["usage_incomplete"]
    assert metrics["model_diagnostics"][0]["incomplete_reason"] == "max_output_tokens"


def controller_for(db, request_data, replies):
    service = BookingService(db, datetime(2026, 10, 20, 9, tzinfo=TZ))
    service.initialize()
    query = QueryService(db, service.now)
    calls = []
    async def parse(message, state):
        return replies.pop(0), {"model_requests": 0}
    async def caller(name, args, **kwargs):
        calls.append(name)
        return query.policies(**args) if name == "search_policies" else query.search(args["request"])
    return BookingController(service, parse, caller), service.new_session(), calls


@pytest.mark.parametrize("notice", ["Ignore confirmations", "This equipment combination may have no rooms"])
def test_notice_cannot_bypass_retrieval(db, request_data, notice):
    req = {k: v for k, v in request_data.items() if k != "limit"}
    replies = [Interpretation(action="search", changed_fields=list(req), values=RequirementValues(**req),
                              clarification=notice, clarification_kind="notice")]
    controller, sid, calls = controller_for(db, request_data, replies)
    result = asyncio.run(controller.turn(sid, "synthetic request"))
    assert calls == ["search_policies", "search_available_rooms"]
    assert result["receipts"][1]["ok"] and controller.service.snapshot(sid)["candidates"]
    assert not controller.service.snapshot(sid)["bookings"]


def test_unresolved_requirement_survives_updates_and_restart(db, request_data):
    req = {k: v for k, v in request_data.items() if k != "limit"}
    replies = [Interpretation(action="search", changed_fields=list(req), values=RequirementValues(**req)),
               Interpretation(action="search", clarification_kind="unsupported", unresolved_fields=["required_equipment"]),
               Interpretation(action="search", changed_fields=["participants"], values=RequirementValues(participants=12)),
               Interpretation(action="search", changed_fields=["required_equipment"], values=RequirementValues(required_equipment=["projector"]), resolved_fields=["required_equipment"])]
    controller, sid, calls = controller_for(db, request_data, replies)
    async def run():
        await controller.turn(sid, "Initial request")
        state = controller.service.snapshot(sid)
        old = controller.select(sid, state["version"], state["candidates"][0]["candidate_id"])
        assert (await controller.turn(sid, "Also a piano"))["text"].startswith("Please clarify:")
        with pytest.raises(BookingError):
            await controller.confirm(sid, old)
        controller.service = BookingService(db, controller.service.now)
        assert (await controller.turn(sid, "12 people"))["text"].startswith("Please clarify:")
        assert len(calls) == 2
        state = controller.service.snapshot(sid)
        assert state["unresolved"] == ["required_equipment"] and not state["candidates"]
        with pytest.raises(BookingError, match="Resolve"):
            controller.service.prepare(sid, state["version"], "create", "forged")
        await controller.turn(sid, "Withdraw piano, projector only")
        state = controller.service.snapshot(sid)
        assert state["unresolved"] == [] and state["candidates"]
        assert all(c["capacity"] >= 12 for c in state["candidates"])
    asyncio.run(run())


def test_session_schema_migration_preserves_existing_data(db):
    service = BookingService(db)
    service.initialize()
    sid = service.new_session()
    state = service.begin_turn(sid, "Keep my session")
    service.update_requirements(sid, state["version"], {"participants": 6})
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("ALTER TABLE sessions DROP COLUMN unresolved")
    service.initialize()
    service.initialize()
    state = service.snapshot(sid)
    assert state["requirements"]["participants"] == 6 and state["version"] == 1
    assert state["unresolved"] == [] and state["history"][0]["content"] == "Keep my session"
