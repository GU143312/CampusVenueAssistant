"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652)."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from agents import ModelBehaviorError

from agent_layer import dialogue
from agent_layer.diagnostics import DiagnosticHooks, ModelRunFailure
from agent_layer.dialogue import Interpretation
from app.credentials import Settings


def response(raw, tokens=1200, status="incomplete"):
    return SimpleNamespace(usage=SimpleNamespace(input_tokens=50, output_tokens=tokens,
        output_tokens_details=SimpleNamespace(reasoning_tokens=1000)),
        output=[SimpleNamespace(type="message", status=status,
                 content=[SimpleNamespace(type="output_text", text=raw)])])


def test_diagnostics_capture_truncation_without_content():
    hooks = DiagnosticHooks()
    asyncio.run(hooks.on_llm_end(None, SimpleNamespace(output_type=Interpretation), response('{"secret":"private-canary"')))
    metrics = hooks.metrics()
    assert metrics["model_requests"] == 1 and metrics["output_tokens"] == 1200
    assert not metrics["usage_incomplete"]
    assert metrics["model_diagnostics"][0]["json_status"] == "invalid"
    assert metrics["model_diagnostics"][0]["at_output_limit"]
    assert "private-canary" not in json.dumps(metrics)


def test_schema_errors_never_include_bad_values():
    hooks = DiagnosticHooks()
    asyncio.run(hooks.on_llm_end(None, SimpleNamespace(output_type=Interpretation), response('{"action":"private-canary"}', 20, "completed")))
    row = hooks.metrics()["model_diagnostics"][0]
    assert row["schema_status"] == "invalid" and "literal_error" in row["schema_error_types"]
    assert "private-canary" not in json.dumps(row)


def test_usage_survives_sdk_validation_failure(monkeypatch):
    async def run(agent, prompt, **kwargs):
        await kwargs["hooks"].on_llm_end(None, agent, response('{"action":'))
        raise ModelBehaviorError("Do not expose this private-canary body")
    monkeypatch.setattr(dialogue, "resolve_settings", lambda: Settings("dummy", "test", "deepseek"))
    monkeypatch.setattr(dialogue.Runner, "run", run)
    with pytest.raises(ModelRunFailure) as exc:
        asyncio.run(dialogue.interpret("test", {"requirements": {}, "history": []}))
    assert exc.value.metrics["output_tokens"] == 1200
    assert "private-canary" not in str(exc.value) + json.dumps(exc.value.metrics)
