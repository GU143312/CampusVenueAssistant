"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.
Trusted orchestration shared by chat UI and executable acceptance scenarios.
"""
import asyncio
import time

from pydantic import ValidationError
from openai import APIStatusError

from agent_layer.dialogue import interpret
from agent_layer.search_agent import select_candidates
from agent_layer.diagnostics import ModelRunFailure
from app.credentials import CredentialError
from app.mcp_client import call_tool
from domain.booking_service import BookingError, BookingService
from domain.schemas import SearchRequest

REQUIRED = ["date_local", "earliest_start", "latest_end", "duration_minutes", "participants", "required_equipment"]


class BookingController:
    def __init__(self, service=None, parser=None, caller=call_tool, *, variant="state", ranker=select_candidates):
        if variant not in ("history", "state", "multi"):
            raise ValueError("variant must be history, state or multi")
        self.service = service or BookingService()
        self.variant = variant
        self.parser = parser or self._interpret
        self.caller = caller
        self.ranker = ranker

    async def _interpret(self, message, state):
        return await interpret(message, state, history_only=self.variant == "history")

    @staticmethod
    def _merge_metrics(metrics, usage):
        for key, value in usage.items():
            if isinstance(value, list):
                metrics.setdefault(key, []).extend(value)
            elif key == "usage_incomplete":
                metrics[key] = metrics.get(key, False) or value
            elif isinstance(value, (int, float)):
                metrics[key] = metrics.get(key, 0) + value
            else:
                metrics[key] = value

    async def _tool(self, name, args, metrics):
        metrics["tool_calls"] = metrics.get("tool_calls", 0) + 1
        if metrics["tool_calls"] > 3:
            raise BookingError("BUDGET_EXCEEDED", "Tool-call limit reached. Please retry.")
        started = time.monotonic()
        trace = {"tool": name}
        metrics.setdefault("tool_trace", []).append(trace)
        try:
            async with asyncio.timeout(25):
                result = await self.caller(name, args, booking=True)
            trace["code"] = result["code"]
            return result
        except Exception as exc:
            trace["code"] = type(exc).__name__
            raise
        finally:
            trace["seconds"] = round(time.monotonic() - started, 3)

    async def query(self, sid, version, metrics):
        state = self.service.snapshot(sid)
        self.service._version(state, version)
        if state["unresolved"]:
            return "Please clarify: unresolved requirements: " + ", ".join(state["unresolved"]) + ". Explicitly resolve or withdraw them.", []
        missing = [key for key in REQUIRED if state["requirements"].get(key) is None]
        if missing:
            return "Please specify: " + ", ".join(missing) + ".", []
        try:
            req = SearchRequest.model_validate(state["requirements"])
        except ValidationError as exc:
            details = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            return "Please correct the requirements: " + details, []
        # Deterministic policy retrieval precedes venue search; evidence is visible.
        policies = await self._tool("search_policies", {"query": "duration opening capacity eligibility conflict", "top_k": 5}, metrics)
        if not policies["ok"] or not policies["data"]["matched"]:
            raise BookingError("POLICY_UNAVAILABLE", "Policy retrieval failed; no recommendation made.")
        receipt = await self._tool("search_available_rooms", {"request": req.model_dump(mode="json")}, metrics)
        if not receipt["ok"]:
            return "Query failed (not no availability): " + receipt["code"] + ". " + receipt["error"]["message"], [policies, receipt]
        proposed = receipt["data"]["candidates"]
        if self.variant == "multi" and proposed:
            proposed, usage = await self.ranker(req.model_dump(mode="json"), policies, receipt)
            self._merge_metrics(metrics, usage)
        metrics["proposed_candidate_ids"] = [c.get("candidate_id") for c in proposed]
        candidates = self.service.publish_candidates(sid, version, proposed)
        metrics["verifier_rejections"] = len(proposed) - len(candidates)
        if not candidates and receipt["data"]["total_matches"]:
            raise BookingError("CANDIDATES_REJECTED", "Search returned options but no proposal passed verification. Query again.")
        if not candidates:
            reasons = receipt["data"]["excluded_rooms_by_first_reason"]
            return "No feasible option under the current hard requirements. Which requirement would you like to change? Exclusions: " + str(reasons), [policies, receipt]
        return f"Found {receipt['data']['total_matches']} slots; showing {len(candidates)} verified options. Select one, review the preview, then confirm. Nothing is booked yet.", [policies, receipt]

    async def turn(self, sid, message):
        started = time.monotonic()
        state = self.service.begin_turn(sid, message)
        version = state["version"]
        metrics, receipts, proposal = {"tool_calls": 0, "variant": self.variant}, [], None
        try:
            parsed, model_metrics = await self.parser(message, state)
            metrics.update(model_metrics)
            blocked = parsed.unresolved_fields
            if parsed.clarification_kind in ("ambiguous", "unsupported") and not blocked:
                blocked = ["request"]  # Fail closed on an inconsistent extractor response.
            self.service.update_requirements(sid, version, parsed.patch(), unresolved=blocked, resolved=parsed.resolved_fields)
            metrics["persistent_unresolved"] = self.service.snapshot(sid)["unresolved"]
            if parsed.action == "search":
                text, receipts = await self.query(sid, version, metrics)
            elif parsed.action == "policy":
                receipt = await self._tool("search_policies", {"query": parsed.policy_query or message, "top_k": 5}, metrics)
                receipts = [receipt]
                text = ("\n".join(c["clause_id"] + ": " + c["text"] for c in receipt["data"]["clauses"])
                        if receipt["ok"] and receipt["data"]["matched"] else "No matching policy evidence; this does not mean no restriction.")
            elif parsed.action == "cancel" and parsed.booking_id:
                proposal = self.service.prepare(sid, version, "cancel", parsed.booking_id)
                text = "Review the cancellation preview and use Confirm exact action. Nothing has been cancelled yet."
            else:
                text = "Provide your date, time window, duration, participants and equipment. Booking/cancellation requires a separate preview and confirmation."
        except ModelRunFailure as exc:
            self._merge_metrics(metrics, exc.metrics)
            text = "Model output could not be validated. No booking was made. Please retry your request."
        except CredentialError as exc:
            text = str(exc)
        except BookingError as exc:
            metrics["error_type"] = exc.code
            text = f"{exc.code}: {exc}"
        except APIStatusError as exc:
            body = exc.body if isinstance(exc.body, dict) else {}
            code = body.get("code")
            nested = body.get("error")
            if isinstance(nested, dict):
                code = nested.get("code", code)
            metrics["api_status"] = exc.status_code
            if code in ("insufficient_quota", "credit_balance_exhausted") or body.get("type") == "insufficient_quota":
                text = "API quota exhausted. Restore credit for the configured API account, then retry. No booking was made."
                metrics["error_type"] = "insufficient_quota"
            elif exc.status_code == 404:
                text = "Configured model is unavailable. Check MODEL_PROVIDER and AGENT_MODEL. No booking was made."
                metrics["error_type"] = "model_or_endpoint_unavailable"
            else:
                text = f"Model API returned HTTP {exc.status_code}. Check account access or retry later. No booking was made."
                metrics["error_type"] = type(exc).__name__
        except Exception as exc:
            # Never echo provider exception bodies, prompts, credentials or headers.
            text = f"Model/tool request failed ({type(exc).__name__}). No booking was made. Check API configuration and retry."
            metrics["error_type"] = type(exc).__name__
        metrics["total_seconds"] = round(time.monotonic() - started, 3)
        self.service.finish_turn(sid, version, text)
        return {"text": text, "receipts": receipts, "metrics": metrics, "proposal": proposal}

    def select(self, sid, version, candidate_id):
        return self.service.prepare(sid, version, "create", candidate_id)

    async def confirm(self, sid, proposal):
        if not proposal:
            raise BookingError("CONFIRMATION_REQUIRED", "Select and review an action first.")
        token = proposal["token"]
        # Retried clicks replay the same durable receipt, even if a network reply
        # was lost. The token itself is the stable operation key.
        with self.service.transaction() as con:
            prior = con.execute("SELECT receipt FROM operations WHERE request_key=? AND session_id=? AND token=?",
                                (token, sid, token)).fetchone()
        if not prior:
            self.service.approve(sid, token)
        started = time.monotonic()
        metrics = {"tool_calls": 0, "variant": self.variant}
        name = "create_booking" if proposal["kind"] == "create" else "cancel_booking"
        receipt = await self._tool(name, {"session_id": sid, "confirmation_token": token, "request_key": token}, metrics)
        receipts = [receipt]
        if receipt["ok"]:
            text = f"Database receipt: {receipt['data']}"
        elif receipt["code"] == "CONFLICT":
            # Query alternatives only. No alternate write and no inherited approval.
            state = self.service.snapshot(sid)
            try:
                text, evidence = await self.query(sid, state["version"], metrics)
            except ModelRunFailure as exc:
                self._merge_metrics(metrics, exc.metrics)
                text, evidence = "Alternative selection failed validation. Please search again.", []
            receipts.extend(evidence)
            text = "Commit conflict: no booking created. " + text + " A new selection and confirmation are required."
        else:
            text = f"{receipt['code']}: {receipt['error']['message']}"
        metrics["total_seconds"] = round(time.monotonic() - started, 3)
        return {"text": text, "receipts": receipts, "metrics": metrics, "proposal": None}
