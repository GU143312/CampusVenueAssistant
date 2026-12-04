"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).

Version-bound alternative adjustment suggestions and deterministic verification.
Keeps BookingService.execute, confirmation/idempotency, and DB transactions intact.
"""
import json
import secrets
import time

from pydantic import ValidationError

from domain.booking_service import BookingError, BookingService
from domain.query_service import QueryService
from domain.schemas import SearchRequest

ALLOWED_SUGGESTION_FIELDS = frozenset({"earliest_start", "latest_end", "required_building"})
_DDL = """CREATE TABLE IF NOT EXISTS alternative_suggestions (
    suggestion_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    original_request TEXT NOT NULL,
    changed_fields TEXT NOT NULL,
    before_values TEXT NOT NULL,
    patch TEXT NOT NULL,
    modified_request TEXT NOT NULL,
    hard_constraint_modified INTEGER NOT NULL,
    hard_constraint_notice TEXT NOT NULL,
    candidate_ids TEXT NOT NULL,
    candidates TEXT NOT NULL,
    evidence TEXT NOT NULL,
    reason TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
)"""


def _req_dump(req: SearchRequest) -> dict:
    """Dump a validated SearchRequest with HH:MM local time strings matching session state."""
    data = req.model_dump(mode="json")
    data["earliest_start"] = data["earliest_start"][:5]
    data["latest_end"] = data["latest_end"][:5]
    return data


def _scope_key(scope):
    """Normalize a SearchRequest scope dict ignoring limit and HH:MM:SS seconds."""
    return {
        k: (v[:5] if k in ("earliest_start", "latest_end") and isinstance(v, str) else v)
        for k, v in scope.items()
        if k != "limit"
    }


def _receipt_supports_proposal(receipt, mod_dump, candidate_ids):
    """Return True iff an ok=True search_available_rooms receipt proves candidate_ids under mod_dump."""
    if not receipt.get("ok") or not receipt.get("data"):
        return False
    data = receipt["data"]
    scope = data.get("searched_scope")
    if not isinstance(scope, dict):
        return False
    by_id = {c["candidate_id"]: c for c in data.get("candidates", []) if isinstance(c, dict) and "candidate_id" in c}
    if not candidate_ids or not all(cid in by_id for cid in candidate_ids):
        return False
    if _scope_key(scope) == _scope_key(mod_dump):
        return True
    # Allow a narrower building/time filter derived from a wider real query receipt
    # on the same date/duration/participants/equipment/preference when every candidate fits.
    invariant_keys = ("date_local", "duration_minutes", "participants", "required_equipment", "preferred_building")
    if any(scope.get(k) != mod_dump.get(k) for k in invariant_keys):
        return False
    scope_bldg = scope.get("required_building")
    mod_bldg = mod_dump.get("required_building")
    if scope_bldg != mod_bldg and not (scope_bldg is None and mod_bldg in ("B", "C")):
        return False
    scope_start, scope_end = scope["earliest_start"][:5], scope["latest_end"][:5]
    mod_start, mod_end = mod_dump["earliest_start"][:5], mod_dump["latest_end"][:5]
    if not (scope_start <= mod_start < mod_end <= scope_end):
        return False
    return all(
        by_id[cid]["start_local"][11:16] >= mod_start
        and by_id[cid]["end_local"][11:16] <= mod_end
        and (mod_bldg is None or by_id[cid]["building"] == mod_bldg)
        for cid in candidate_ids
    )


def _constraint_notice(changed_fields, before_values, patch):
    parts = []
    for field in changed_fields:
        before = before_values.get(field)
        after = patch.get(field)
        before_label = "Any" if field == "required_building" and before is None else str(before)
        after_label = "Any" if field == "required_building" and after is None else str(after)
        parts.append(f"{field}: {before_label} -> {after_label}")
    return "Changes hard constraint(s): " + "; ".join(parts)


class SuggestionService:
    """Server-side storage and verification for version-bound alternative suggestions."""

    def __init__(self, path=None, now=None, *, service=None):
        self.service = service or BookingService(path, now)
        self.path = self.service.path
        self.now = self.service.now

    def initialize(self):
        with self.service.transaction() as con:
            con.execute(_DDL)

    @staticmethod
    def _ensure_table(con):
        con.execute(_DDL)

    @staticmethod
    def _decode(row):
        return {
            "suggestion_id": row["suggestion_id"],
            "session_id": row["session_id"],
            "version": row["version"],
            "original_request": json.loads(row["original_request"]),
            "changed_fields": json.loads(row["changed_fields"]),
            "before_values": json.loads(row["before_values"]),
            "patch": json.loads(row["patch"]),
            "modified_request": json.loads(row["modified_request"]),
            "hard_constraint_modified": bool(row["hard_constraint_modified"]),
            "hard_constraint_notice": row["hard_constraint_notice"],
            "candidate_ids": json.loads(row["candidate_ids"]),
            "candidates": json.loads(row["candidates"]),
            "evidence": json.loads(row["evidence"]),
            "reason": row["reason"],
            "active": bool(row["active"]),
        }

    def active_for_session(self, sid):
        with self.service.transaction() as con:
            self._ensure_table(con)
            state = self.service._state(con, sid)
            rows = con.execute(
                "SELECT * FROM alternative_suggestions WHERE session_id=? AND version=? AND active=1 ORDER BY rowid",
                (sid, state["version"]),
            ).fetchall()
            return [self._decode(r) for r in rows]

    def publish(self, sid, version, original_requirements, proposals, alt_receipts, *, allowed_fields=None):
        """Verify proposed adjustments against real read-only receipts and QueryService, then store for (sid, version)."""
        orig_req = SearchRequest.model_validate(original_requirements)
        orig_dump = _req_dump(orig_req)
        permitted = set(ALLOWED_SUGGESTION_FIELDS)
        if allowed_fields is not None:
            requested_allowed = set(allowed_fields)
            if not requested_allowed <= ALLOWED_SUGGESTION_FIELDS:
                raise BookingError("INVALID_ARGUMENT", "Unsupported adjustable field.")
            permitted &= requested_allowed

        query_service = QueryService(self.path, self.now)
        verified_items = []
        seen_patches = set()
        rejected = 0

        for item in proposals or []:
            changed_fields = list(dict.fromkeys(item.get("changed_fields") or ()))
            patch = dict(item.get("patch") or {})
            candidate_ids = list(dict.fromkeys(item.get("candidate_ids") or ()))[:5]
            reason = str(item.get("reason") or "").strip()

            if not changed_fields or set(changed_fields) != set(patch) or not set(changed_fields) <= permitted:
                rejected += 1
                continue

            raw_modified = dict(original_requirements) | patch
            try:
                mod_req = SearchRequest.model_validate(raw_modified)
            except ValidationError:
                rejected += 1
                continue
            mod_dump = _req_dump(mod_req)
            norm_patch = {k: mod_dump.get(k) for k in changed_fields}
            if not any(norm_patch[k] != orig_dump.get(k) for k in changed_fields):
                rejected += 1
                continue

            patch_key = json.dumps(norm_patch, sort_keys=True)
            if patch_key in seen_patches:
                continue

            supporting = [r for r in (alt_receipts or []) if _receipt_supports_proposal(r, mod_dump, candidate_ids)]
            if not supporting:
                rejected += 1
                continue

            check = query_service.search(mod_dump | {"limit": 20})
            if not check["ok"] or not check["data"]["candidates"]:
                rejected += 1
                continue
            canonical_by_id = {c["candidate_id"]: c for c in check["data"]["candidates"]}
            canonical = [canonical_by_id[cid] for cid in candidate_ids if cid in canonical_by_id]
            if len(canonical) != len(candidate_ids) or not canonical:
                rejected += 1
                continue

            receipt = supporting[0]
            before_values = {k: orig_dump.get(k) for k in changed_fields}
            notice = _constraint_notice(changed_fields, before_values, {k: mod_dump.get(k) for k in changed_fields})
            seen_patches.add(patch_key)
            verified_items.append({
                "original_request": orig_dump,
                "changed_fields": changed_fields,
                "before_values": before_values,
                "patch": {k: mod_dump.get(k) for k in changed_fields},
                "modified_request": mod_dump,
                "hard_constraint_modified": True,
                "hard_constraint_notice": notice,
                "candidate_ids": candidate_ids,
                "candidates": canonical,
                "evidence": {
                    "tool": "search_available_rooms",
                    "call_id": receipt.get("meta", {}).get("call_id"),
                    "total_matches": receipt["data"]["total_matches"],
                    "searched_scope": receipt["data"]["searched_scope"],
                    "queried_at": receipt["data"]["queried_at"],
                    "candidate_ids": candidate_ids,
                },
                "reason": reason or notice,
            })
            if len(verified_items) == 2:
                break

        stored = []
        with self.service.transaction() as con:
            self._ensure_table(con)
            state = self.service._state(con, sid)
            self.service._version(state, version)
            if state["unresolved"]:
                raise BookingError("UNRESOLVED_REQUIREMENTS", "Clarify or withdraw unresolved requirements before suggesting alternatives.")
            con.execute("UPDATE alternative_suggestions SET active=0 WHERE session_id=?", (sid,))
            now_ts = time.time()
            for item in verified_items:
                sug_id = "sug_" + secrets.token_hex(8)
                con.execute(
                    """INSERT INTO alternative_suggestions(
                        suggestion_id, session_id, version, original_request, changed_fields,
                        before_values, patch, modified_request, hard_constraint_modified,
                        hard_constraint_notice, candidate_ids, candidates, evidence, reason, active, created_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                    (
                        sug_id, sid, version, json.dumps(item["original_request"]), json.dumps(item["changed_fields"]),
                        json.dumps(item["before_values"]), json.dumps(item["patch"]), json.dumps(item["modified_request"]),
                        int(item["hard_constraint_modified"]), item["hard_constraint_notice"],
                        json.dumps(item["candidate_ids"]), json.dumps(item["candidates"]),
                        json.dumps(item["evidence"]), item["reason"], now_ts,
                    ),
                )
                stored.append({"suggestion_id": sug_id, "session_id": sid, "version": version, "active": True, **item})
        return stored, rejected

    def apply(self, sid, version, suggestion_id):
        """Apply a version-bound suggestion without writing any booking; bumps version and invalidates old state."""
        with self.service.transaction() as con:
            self._ensure_table(con)
            state = self.service._state(con, sid)
            self.service._version(state, version)
            if state["unresolved"]:
                raise BookingError("UNRESOLVED_REQUIREMENTS", "Resolve all requirements before applying a suggestion.")
            row = con.execute(
                "SELECT * FROM alternative_suggestions WHERE suggestion_id=? AND session_id=?",
                (suggestion_id, sid),
            ).fetchone()
            if row is None or not row["active"] or row["version"] != state["version"]:
                raise BookingError("STALE_SUGGESTION", "Suggestion expired or was invalidated by a newer message. Search again.")
            patch = json.loads(row["patch"])
            if not patch or not set(patch) <= ALLOWED_SUGGESTION_FIELDS:
                raise BookingError("INVALID_ARGUMENT", "Suggested adjustment touches unsupported fields.")
            merged = state["requirements"] | patch
            SearchRequest.model_validate(merged)

            con.execute("UPDATE proposals SET active=0 WHERE session_id=?", (sid,))
            con.execute("UPDATE alternative_suggestions SET active=0 WHERE session_id=?", (sid,))
            new_version = state["version"] + 1
            history = (state["history"] + [{"role": "user", "content": f"Apply adjustment ({suggestion_id}): {patch}"}])[-12:]
            con.execute(
                "UPDATE sessions SET version=?,requirements=?,candidates='[]',history=? WHERE session_id=?",
                (new_version, json.dumps(merged), json.dumps(history), sid),
            )
            return {
                "suggestion_id": suggestion_id,
                "previous_version": version,
                "version": new_version,
                "changed_fields": json.loads(row["changed_fields"]),
                "before_values": json.loads(row["before_values"]),
                "patch": patch,
                "requirements": merged,
            }
