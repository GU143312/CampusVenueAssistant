"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.
Trusted orchestration shared by chat UI and executable acceptance scenarios.
"""
import asyncio
import time

from pydantic import ValidationError
from openai import APIStatusError

from agent_layer.alternative_search import (
    ALL_ADJUSTABLE_FIELDS,
    ALT_BUDGET,
    interpret_alt,
    run_delegated_search_alternatives,
    run_single_coordinator_alternatives,
)
from agent_layer.dialogue import interpret
from agent_layer.search_agent import select_candidates
from agent_layer.diagnostics import ModelRunFailure
from app.credentials import CredentialError
from app.mcp_client import READONLY_TOOLS, call_tool
from domain.booking_service import BookingError, BookingService
from domain.schemas import SearchRequest
from domain.suggestion_service import SuggestionService

REQUIRED = ["date_local", "earliest_start", "latest_end", "duration_minutes", "participants", "required_equipment"]
VARIANTS = ("history", "state", "multi", "single_alt", "multi_alt")


class BookingController:
    def __init__(self, service=None, parser=None, caller=call_tool, *, variant="state", ranker=select_candidates, advisor=None):
        if variant not in VARIANTS:
            raise ValueError("variant must be history, state, multi, single_alt or multi_alt")
        self.service = service or BookingService()
        self.suggestions = SuggestionService(service=self.service)
        self.variant = variant
        self.parser = parser or (self._interpret_alt if variant in ("single_alt", "multi_alt") else self._interpret)
        self.caller = caller
        self.ranker = ranker
        self.advisor = advisor

    async def _interpret(self, message, state):
        return await interpret(message, state, history_only=self.variant == "history")

    async def _interpret_alt(self, message, state):
        return await interpret_alt(message, state, pending_suggestions=state.get("pending_suggestions", ()))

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

    async def _tool(self, name, args, metrics, *, limit=None):
        max_calls = limit or (ALT_BUDGET["max_total_tool_calls_per_turn"] if self.variant in ("single_alt", "multi_alt") else 3)
        metrics["tool_calls"] = metrics.get("tool_calls", 0) + 1
        if metrics["tool_calls"] > max_calls:
            raise BookingError("BUDGET_EXCEEDED", "Tool-call limit reached. Please retry.")
        started = time.monotonic()
        trace = {"tool": name}
        metrics.setdefault("tool_trace", []).append(trace)
        try:
            async with asyncio.timeout(25):
                result = await self.caller(name, args, booking=name not in READONLY_TOOLS)
            trace["code"] = result["code"]
            return result
        except Exception as exc:
            trace["code"] = type(exc).__name__
            raise
        finally:
            trace["seconds"] = round(time.monotonic() - started, 3)

    async def _advise_alternatives(self, state, req, policies, receipt, adjustable_fields):
        req_dump = req.model_dump(mode="json")
        if self.advisor is not None:
            return await self.advisor(
                variant=self.variant,
                requirements=req_dump,
                adjustable_fields=adjustable_fields,
                policies=policies,
                zero_match_receipt=receipt,
                state=state if self.variant == "single_alt" else None,
                caller=self.caller,
            )
        if self.variant == "single_alt":
            return await run_single_coordinator_alternatives(
                req_dump, adjustable_fields, policies, receipt, state, caller=self.caller
            )
        return await run_delegated_search_alternatives(
            req_dump, adjustable_fields, policies, receipt, caller=self.caller
        )

    async def query(self, sid, version, metrics, *, adjustable_fields=None, allow_alternatives=True):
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
            if allow_alternatives and self.variant in ("single_alt", "multi_alt"):
                allowed = list(ALL_ADJUSTABLE_FIELDS) if adjustable_fields is None else list(adjustable_fields)
                if not allowed:
                    metrics["alternative_status"] = "no_adjustable_fields"
                    return "No feasible option under the current hard requirements (time and building adjustments are locked). Exclusions: " + str(reasons), [policies, receipt]
                try:
                    alt = await self._advise_alternatives(state, req, policies, receipt, allowed)
                except ModelRunFailure as exc:
                    if exc.metrics.get("alt_tool_failures", 0) > 0 and exc.metrics.get("alt_tool_successes", 0) == 0:
                        self._merge_metrics(metrics, exc.metrics)
                        metrics["alternative_status"] = "alternative_query_failed"
                        return "No feasible option under the current hard requirements (0 matches). Alternative venue queries failed or timed out; no unverified options shown. Exclusions: " + str(reasons), [policies, receipt]
                    raise
                self._merge_metrics(metrics, alt.get("metrics", {}))
                all_receipts = [policies, receipt, *alt.get("receipts", ())]
                if alt.get("alt_tool_failures", 0) > 0 and alt.get("alt_tool_successes", 0) == 0:
                    metrics["alternative_status"] = "alternative_query_failed"
                    return "No feasible option under the current hard requirements (0 matches). Alternative venue queries failed or timed out; no unverified options shown. Exclusions: " + str(reasons), all_receipts
                published, rejected = self.suggestions.publish(
                    sid, version, state["requirements"], alt.get("alternatives", []), alt.get("receipts", []), allowed_fields=allowed
                )
                metrics["suggestion_verifier_rejections"] = metrics.get("suggestion_verifier_rejections", 0) + rejected
                if published:
                    metrics["alternative_status"] = "suggestions_proposed"
                    metrics["proposed_suggestion_ids"] = [s["suggestion_id"] for s in published]
                    lines = [f"No feasible option under the original requirements ({alt.get('diagnosis', '0 matches')}). Verified adjustment options (original requirements remain unchanged until you apply one):"]
                    for idx, sug in enumerate(published, 1):
                        rooms = ", ".join(f"{c['room_id']} {c['start_local'][11:16]}-{c['end_local'][11:16]}" for c in sug["candidates"][:3])
                        lines.append(f"{idx}. [{sug['suggestion_id']}] {sug['hard_constraint_notice']} — verified slots: {rooms}")
                    return "\n".join(lines), all_receipts
                if alt.get("status") == "tool_failed":
                    metrics["alternative_status"] = "alternative_query_failed"
                    return "No feasible option under the current hard requirements (0 matches). Alternative venue queries failed or timed out; no unverified options shown. Exclusions: " + str(reasons), all_receipts
                if rejected:
                    metrics["alternative_status"] = "suggestions_rejected_by_verifier"
                    return "No feasible option under the current hard requirements, and proposed adjustments failed verification. Which requirement would you like to change? Exclusions: " + str(reasons), all_receipts
                metrics["alternative_status"] = "no_feasible_alternative"
                diag = alt.get("diagnosis", "")
                return f"No feasible option under the current hard requirements, and verified checks found no feasible time-window or building adjustment. {diag} Which requirement would you like to change? Exclusions: {reasons}", all_receipts
            return "No feasible option under the current hard requirements. Which requirement would you like to change? Exclusions: " + str(reasons), [policies, receipt]
        return f"Found {receipt['data']['total_matches']} slots; showing {len(candidates)} verified options. Select one, review the preview, then confirm. Nothing is booked yet.", [policies, receipt]

    async def turn(self, sid, message):
        started = time.monotonic()
        pending_before = self.suggestions.active_for_session(sid) if self.variant in ("single_alt", "multi_alt") else []
        state = self.service.begin_turn(sid, message)
        version = state["version"]
        metrics, receipts, proposal = {"tool_calls": 0, "variant": self.variant}, [], None
        try:
            parser_state = state | {"pending_suggestions": pending_before} if self.variant in ("single_alt", "multi_alt") else state
            parsed, model_metrics = await self.parser(message, parser_state)
            metrics.update(model_metrics)
            blocked = parsed.unresolved_fields
            if parsed.clarification_kind in ("ambiguous", "unsupported") and not blocked:
                blocked = ["request"]  # Fail closed on an inconsistent extractor response.
            self.service.update_requirements(sid, version, parsed.patch(), unresolved=blocked, resolved=parsed.resolved_fields)
            metrics["persistent_unresolved"] = self.service.snapshot(sid)["unresolved"]
            if parsed.action == "search":
                adjustable = getattr(parsed, "adjustable_fields", None)
                text, receipts = await self.query(sid, version, metrics, adjustable_fields=adjustable)
            elif parsed.action == "policy":
                receipt = await self._tool("search_policies", {"query": parsed.policy_query or message, "top_k": 5}, metrics)
                receipts = [receipt]
                text = ("\n".join(c["clause_id"] + ": " + c["text"] for c in receipt["data"]["clauses"])
                        if receipt["ok"] and receipt["data"]["matched"] else "No matching policy evidence; this does not mean no restriction.")
            elif parsed.action == "cancel" and parsed.booking_id:
                proposal = self.service.prepare(sid, version, "cancel", parsed.booking_id)
                text = "Review the cancellation preview and use Confirm exact action. Nothing has been cancelled yet."
            else:
                if pending_before and self.variant in ("single_alt", "multi_alt"):
                    text = "Kept your original requirements unchanged; previous adjustment suggestions are no longer active."
                else:
                    text = "Provide your date, time window, duration, participants and equipment. Booking/cancellation requires a separate preview and confirmation."
        except ModelRunFailure as exc:
            self._merge_metrics(metrics, exc.metrics)
            if exc.metrics.get("alt_tool_failures", 0) > 0 and exc.metrics.get("alt_tool_successes", 0) == 0:
                metrics["alternative_status"] = "alternative_query_failed"
                text = "Original query returned 0 matches, and alternative venue queries failed or timed out. No booking or adjustment was applied."
            else:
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
        active_suggestions = self.suggestions.active_for_session(sid) if self.variant in ("single_alt", "multi_alt") else []
        return {"text": text, "receipts": receipts, "metrics": metrics, "proposal": proposal, "suggestions": active_suggestions}

    async def apply_suggestion(self, sid, version, suggestion_id):
        """Apply a version-bound adjustment suggestion and re-query without booking."""
        started = time.monotonic()
        applied = self.suggestions.apply(sid, version, suggestion_id)
        new_version = applied["version"]
        metrics = {"tool_calls": 0, "variant": self.variant}
        receipts = []
        try:
            text, receipts = await self.query(sid, new_version, metrics, allow_alternatives=False)
        except BookingError as exc:
            metrics["error_type"] = exc.code
            text = f"{exc.code}: {exc}"
        full_text = f"Applied adjustment ({applied['patch']}). {text}"
        metrics["total_seconds"] = round(time.monotonic() - started, 3)
        self.service.finish_turn(sid, new_version, full_text)
        return {
            "text": full_text,
            "receipts": receipts,
            "metrics": metrics,
            "proposal": None,
            "suggestions": [],
            "version": new_version,
            "applied": applied,
        }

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
        receipt = await self._tool(name, {"session_id": sid, "confirmation_token": token, "request_key": token}, metrics, limit=3)
        receipts = [receipt]
        if receipt["ok"]:
            text = f"Database receipt: {receipt['data']}"
        elif receipt["code"] == "CONFLICT":
            # Query alternatives only. No alternate write and no inherited approval.
            state = self.service.snapshot(sid)
            try:
                text, evidence = await self.query(sid, state["version"], metrics, allow_alternatives=False)
            except ModelRunFailure as exc:
                self._merge_metrics(metrics, exc.metrics)
                text, evidence = "Alternative selection failed validation. Please search again.", []
            receipts.extend(evidence)
            text = "Commit conflict: no booking created. " + text + " A new selection and confirmation are required."
        else:
            text = f"{receipt['code']}: {receipt['error']['message']}"
        metrics["total_seconds"] = round(time.monotonic() - started, 3)
        return {"text": text, "receipts": receipts, "metrics": metrics, "proposal": None}
