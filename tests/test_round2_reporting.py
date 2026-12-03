"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652)."""
import json

import pytest

from evals.round2_cases import REGRESSIONS
from scripts.evaluate_booking import digest, summarize
from scripts.summarize_round2 import verified


def test_report_rejects_duplicate_trials_and_wrong_phase(tmp_path):
    base = dict(turns=[], seconds=1, passed=True, variant="state", proposed_candidates=0, invalid_proposed_candidates=0,
                displayed_candidates=0, invalid_displayed_candidates=0, confirmed_bookings=0,
                invalid_executed_bookings=0, unauthorized_writes=0, conflict_expected=False, conflict_recovered=False)
    episodes = [base | {"case_id": c["id"], "repeat": rep} for c in REGRESSIONS for rep in (1, 2, 3)]
    frozen = {"version": "test"}
    report = {"complete": True, "phase": "regression-after", "variant": "state", "manifest_sha256": digest(frozen),
              "episodes": episodes, "summary": summarize(episodes, 3)}
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    assert verified(path, frozen, REGRESSIONS, "regression-after", "state")["complete"]
    with pytest.raises(ValueError, match="mismatched"):
        verified(path, frozen, REGRESSIONS, "heldout", "state")
    report["episodes"][-1] = report["episodes"][0]
    path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="mismatched"):
        verified(path, frozen, REGRESSIONS, "regression-after", "state")
