import asyncio
import json

import pytest

from evals.alternative_acceptance.run_heldout import write_heldout_summary
from scripts import evaluate_alternatives, evaluate_booking
from scripts.summarize_evaluation import requirement_mismatch_note
from storage.repository import ROOT


@pytest.mark.parametrize(("actual", "expected"), [
    ({"participants": 4, "extra actual key": "private text"}, {"participants": 4}),
    ({}, {"required_building": None}),
    ({}, {"required_equipment": []}),
    ({"required_equipment": ["b", "a"]}, {"required_equipment": ["a", "b"]}),
    ({}, None),
])
def test_equal_requirements_preserve_partial_label_semantics(actual, expected):
    row = {}
    assert evaluate_booking.requirements_match(actual, expected, report=row)
    assert row == {}


def test_requirement_diagnostic_keeps_only_sorted_schema_fields():
    actual = {"required_equipment": ["private actual value"], "private actual key": "private"}
    expected = {"required_equipment": ["private expected value"], "participants": 4, "private expected key": 7}
    row = {}
    assert not evaluate_booking.requirements_match(actual, expected, report=row)
    assert row == {"requirement_mismatch_fields": ["participants", "required_equipment"]}
    assert not evaluate_booking.requirements_match(actual, expected)


def test_unknown_expected_key_still_fails_without_disclosure():
    row = {}
    assert not evaluate_booking.requirements_match({}, {"private key": "private value"}, report=row)
    assert row == {"requirement_mismatch_fields": []}


@pytest.mark.parametrize(("fields", "note"), [
    (None, ""),
    ("participants private text", ""),
    ({"participants": "private value"}, ""),
    (["required_equipment", "private key", {"private key": "private value"}, "participants", "participants"],
     " (fields: participants, required_equipment)"),
])
def test_report_filters_untrusted_diagnostics_and_reads_legacy_rows(fields, note):
    row = {"requirement_mismatch_fields": fields} if fields is not None else {}
    assert requirement_mismatch_note(row) == note


def test_archived_sanitized_heldout_result_renders_identical_public_reports(tmp_path):
    archived = ROOT / "evals/results/2026-12-04-alt-heldout-rerun"
    report = json.loads((archived / "heldout-public.json").read_text(encoding="utf-8"))
    cases = [{"id": cid} for cid in sorted({e["case_id"] for e in report["episodes"]})]
    write_heldout_summary(tmp_path, report, cases, report["heldout_cases_sha256"], report["dev_manifest_sha256"])
    for filename in ("HELD_OUT_REPORT.md", "heldout-summary.csv"):
        assert (tmp_path / filename).read_bytes() == (archived / filename).read_bytes()


def test_booking_episode_records_first_semantic_failure_without_input(monkeypatch):
    async def turn(controller, sid, message):
        return {"metrics": {}, "receipts": []}

    monkeypatch.setattr(evaluate_booking.BookingController, "turn", turn)
    case = {"id": "fixture", "category": "clarification", "action": "none",
            "steps": [{"text": "private prompt", "outcome": "clarify",
                       "expect": {"participants": "private value", "private key": 1}}]}
    row = asyncio.run(evaluate_booking.episode(case, "state", 1))
    assert not row["passed"] and row["failure"] == "expected_requirement_state"
    assert row["requirement_mismatch_fields"] == ["participants"]
    assert "private" not in json.dumps(row)
    assert evaluate_booking.summarize([row], 1)["failures"] == {"expected_requirement_state": 1}


def test_alternative_episode_captures_mismatch_at_original_check(monkeypatch):
    cases = json.loads(evaluate_alternatives.DEFAULT_CASES.read_text(encoding="utf-8-sig"))
    case = next(c for c in cases if c["id"] == "D07")

    async def turn(controller, sid, message):
        state = controller.service.begin_turn(sid, message)
        extracted = case["original"] | {"required_building": None}
        controller.service.update_requirements(sid, state["version"], extracted)
        return {"metrics": {}}

    monkeypatch.setattr(evaluate_alternatives.BookingController, "turn", turn)
    row = asyncio.run(evaluate_alternatives.episode(case, "multi_alt", 2))
    assert not row["passed"] and row["failure"] == "original_requirements_preserved"
    assert row["requirement_mismatch_fields"] == ["required_building"]


def test_suggestion_verifier_retains_failure_label_and_diagnoses_modified_request():
    suggestion = {"changed_fields": ["latest_end"], "version": 1, "session_id": "fixture",
                  "hard_constraint_modified": True, "hard_constraint_notice": "private text",
                  "patch": {"latest_end": "private value"}, "modified_request": {}}
    case = {"allowed_fields": ["latest_end"], "original": {"participants": 4}}
    row = {}
    assert evaluate_alternatives._verify_suggestion(None, "fixture", 1, suggestion, case, [], report=row) == (
        False, "modified_request_mismatch")
    assert row == {"requirement_mismatch_fields": ["latest_end", "participants"]}
