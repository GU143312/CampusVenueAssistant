"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).
Capture structural diagnostics before SDK output validation, never prompt/output text.
"""
import json

from agents import RunHooks
from pydantic import ValidationError


class ModelRunFailure(Exception):
    def __init__(self, error_type, metrics):
        super().__init__(error_type)
        self.metrics = metrics | {"error_type": error_type}


class DiagnosticHooks(RunHooks):
    def __init__(self, limit=1200):
        self.limit = limit
        self.responses = []
        self.transport_observed = False

    def attach(self, client, output_type):
        """Observe provider status/usage BEFORE SDK rejects incomplete responses."""
        original = client.responses.create

        async def observed(**kwargs):
            response = await original(**kwargs)
            self.transport_observed = True
            self.capture(response, output_type)
            row = self.responses[-1]
            row["response_status"] = response.status
            detail = getattr(response, "incomplete_details", None)
            reason = getattr(detail, "reason", None)
            row["incomplete_reason"] = reason if reason in (None, "max_output_tokens", "content_filter") else "other"
            return response
        client.responses.create = observed

    async def on_llm_end(self, context, agent, response):
        if not self.transport_observed:
            self.capture(response, agent.output_type)

    def capture(self, response, output_type):
        usage = response.usage
        texts = [part.text for item in response.output if getattr(item, "type", None) == "message"
                 for part in item.content if getattr(part, "type", None) == "output_text"]
        raw = "".join(texts)
        row = {"input_tokens": getattr(usage, "input_tokens", 0), "output_tokens": getattr(usage, "output_tokens", 0),
               "reasoning_tokens": getattr(getattr(usage, "output_tokens_details", None), "reasoning_tokens", 0),
               "usage_present": usage is not None,
               "output_characters": len(raw), "at_output_limit": getattr(usage, "output_tokens", 0) >= self.limit,
               "message_statuses": sorted({item.status for item in response.output if getattr(item, "type", None) == "message"}),
               "output_item_types": sorted({item.type for item in response.output})}
        try:
            json.loads(raw)
            row["json_status"] = "valid"
        except json.JSONDecodeError as exc:
            row.update(json_status="invalid", json_error_position=exc.pos)
        if row["json_status"] == "valid" and hasattr(output_type, "model_validate_json"):
            try:
                output_type.model_validate_json(raw)
                row["schema_status"] = "valid"
            except ValidationError as exc:
                row["schema_status"] = "invalid"
                # Error codes only: validation inputs and messages can contain user text.
                row["schema_error_types"] = sorted({e["type"] for e in exc.errors()})
                allowed = {"action", "changed_fields", "values", "clarification", "clarification_kind", "policy_query", "booking_id",
                           "date_local", "earliest_start", "latest_end", "duration_minutes", "participants", "required_equipment",
                           "required_building", "preferred_building", "unresolved_fields", "resolved_fields", "candidate_ids"}
                row["schema_error_paths"] = sorted({".".join(str(part) if isinstance(part, int) or part in allowed else "<field>"
                                                             for part in e["loc"]) for e in exc.errors()})
        self.responses.append(row)

    def metrics(self):
        return {"model_requests": len(self.responses),
                "input_tokens": sum(r["input_tokens"] for r in self.responses),
                "output_tokens": sum(r["output_tokens"] for r in self.responses),
                "model_diagnostics": self.responses.copy(),
                "usage_incomplete": not self.responses or any(not r["usage_present"] for r in self.responses)}
