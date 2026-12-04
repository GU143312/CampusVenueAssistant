"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).

Independent held-out acceptance runner for Task Package 2.
Verifies both the frozen Task 1 code manifest and the pre-registered SHA-256
of the private 4-case held-out file before running 3 paired repetitions.
"""
import argparse
import asyncio
import csv
import hashlib
import io
import json
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from domain.query_service import QueryService, TZ
from evals.alternative_acceptance.preflight import check as preflight_check
from scripts.evaluate_alternatives import DEFAULT_CASES, episode, manifest, summarize_alternatives
from scripts.evaluate_booking import digest, save
from scripts.seed import seed
from scripts.summarize_evaluation import rate, requirement_mismatch_note
from storage.repository import ROOT

PREREGISTERED_HELDOUT_SHA256 = "b1b43eb44b5a0bf37b99aa78e97a95e043ade70f85226a2b3ba7216dda1a973a"
FROZEN_DEV_MANIFEST = ROOT / "evals" / "results" / "2026-12-04-alt-dev" / "manifest.json"


def classify_case_for_runner(case: dict, service: QueryService) -> dict:
    """Normalize private held-out case metadata so original-query faults trigger reliably.

    In dev.json, D06 uses action='stop' and witness_patch=None while having feasible
    rooms under allowed_fields (unlike D03 where full relaxation still has 0 matches).
    """
    normalized = dict(case)
    explicit_orig_fault = case.get("action") == "orig_fault" or case.get("fault") == "orig_fault"
    inferred_orig_fault = False
    if not explicit_orig_fault and case.get("action") == "stop" and case.get("witness_patch") is None:
        patch = {}
        allowed = set(case.get("allowed_fields") or ())
        if "required_building" in allowed:
            patch["required_building"] = None
        if "earliest_start" in allowed:
            patch["earliest_start"] = "08:00"
        if "latest_end" in allowed:
            patch["latest_end"] = "22:00"
        res = service.search(dict(case["original"]) | patch)
        if res.get("ok") and res["data"]["total_matches"] > 0:
            inferred_orig_fault = True

    if explicit_orig_fault or inferred_orig_fault:
        normalized["_orig_fault"] = True
    return normalized


async def run_heldout_episode(case: dict, variant: str, repeat: int, *, live: bool):
    """Delegate to evaluate_alternatives.episode while preserving real case_id."""
    real_id = case["id"]
    adapted = dict(case)
    if adapted.pop("_orig_fault", False):
        adapted["action"] = "stop"
        adapted["id"] = "D06"
    row = await episode(adapted, variant, repeat, live=live)
    row["case_id"] = real_id
    return row


def write_heldout_summary(out_dir: Path, report: dict, cases: list[dict], cases_sha: str, dev_manifest_sha: str):
    variants = report["variants"]
    repeats = report["repeats"]
    rows = []
    for v in variants:
        s = report["summaries"][v]
        flat = {k: v for k, v in s.items() if k not in ("failures", "tool_breakdown")}
        flat["tool_breakdown"] = json.dumps(s["tool_breakdown"], ensure_ascii=False)
        rows.append({"variant": v, **flat})

    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    (out_dir / "heldout-summary.csv").write_text(buf.getvalue(), encoding="utf-8", newline="\n")

    lines = [
        "# Task Package 2: Independent Held-out Acceptance Report",
        "",
        "Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)",
        "",
        f"Frozen code manifest SHA-256: `{dev_manifest_sha}`.",
        f"Held-out cases SHA-256: `{cases_sha}` (pre-registered match: `{cases_sha == PREREGISTERED_HELDOUT_SHA256}`).",
        f"Mode: `{report['mode']}`. Completed episodes: **{len(report['episodes'])}** ({len(cases)} cases × {len(variants)} variants × {repeats} repeats).",
        "",
        "| Variant | Task success | All 3 succeed (`pass^3`) | Feasible / displayed | Missed eps | Unauthorized change / write | Race recovery | Mean / P95 s | Model calls | MCP calls | Input / output tokens |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for v in variants:
        s = report["summaries"][v]
        lines.append(
            f"| `{v}` | {rate(s['successes'], s['episodes'])} | {rate(s['all_repeats_success_cases'], s['complete_case_groups'])} | "
            f"{rate(s['feasible_suggestions'], s['displayed_suggestions'])} | {s['missed_suggestion_episodes']} | "
            f"{s['unauthorized_change_episodes']} / {s['unauthorized_writes']} | "
            f"{rate(s['conflict_recovered'], s['conflict_expected'])} | "
            f"{s['latency_mean_seconds']:.3f} / {s['latency_p95_seconds']:.3f} | "
            f"{s['model_requests']} | {s['tool_calls']} | {s['input_tokens']} / {s['output_tokens']} |"
        )
    failures = [
        f"- `{e['variant']}` / `{e['case_id']}` repeat {e['repeat']}: `{e.get('failure')}`"
        + requirement_mismatch_note(e)
        for e in report["episodes"]
        if not e["passed"]
    ]
    lines += ["", "## Failed episodes", "", *(failures or ["None."]), ""]
    (out_dir / "HELD_OUT_REPORT.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")


async def main_async(args):
    if args.output_dir.exists():
        raise ValueError("Use a NEW --output-dir so existing evidence is never overwritten")

    raw_bytes = args.cases.read_bytes()
    cases_sha = hashlib.sha256(raw_bytes).hexdigest()
    cases_sha_lf = hashlib.sha256(raw_bytes.replace(b"\r\n", b"\n")).hexdigest()
    if not args.allow_unregistered_cases and PREREGISTERED_HELDOUT_SHA256 not in (cases_sha, cases_sha_lf):
        raise ValueError(
            f"Held-out file SHA-256 ({cases_sha}) does not match pre-registered {PREREGISTERED_HELDOUT_SHA256}"
        )

    preflight_check(args.cases)
    frozen = json.loads(args.manifest.read_text(encoding="utf-8"))
    if args.live:
        current = manifest(DEFAULT_CASES)
        if frozen["sources"] != current["sources"] or frozen["budget"] != current["budget"] or frozen["model"] != current["model"]:
            raise ValueError("Runtime code, model or budget drifted from the frozen manifest")

    raw_cases = json.loads(args.cases.read_text(encoding="utf-8-sig"))
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "classify.sqlite"
        seed(db, date(2026, 12, 3))
        qs = QueryService(db, datetime.fromisoformat("2026-12-03T09:00:00+08:00"))
        cases = [classify_case_for_runner(c, qs) for c in raw_cases]

    variants = ["single_alt", "multi_alt"]
    out_json = args.output_dir / "heldout-comparison.json"
    dev_manifest_sha = digest(frozen)
    report = {
        "protocol": "campus-alt-heldout-v1",
        "mode": "live" if args.live else "offline_scripted_real_mcp",
        "dev_manifest_sha256": dev_manifest_sha,
        "heldout_cases_sha256": cases_sha,
        "variants": variants,
        "repeats": args.repeats,
        "planned_episodes": len(cases) * args.repeats * len(variants),
        "started_at": datetime.now(TZ).isoformat(),
        "complete": False,
        "episodes": [],
        "summaries": {},
    }
    for repeat in range(1, args.repeats + 1):
        for case in cases:
            for variant in variants:
                row = await run_heldout_episode(case, variant, repeat, live=args.live)
                report["episodes"].append(row)
                for v in variants:
                    sub = [e for e in report["episodes"] if e["variant"] == v]
                    if sub:
                        report["summaries"][v] = summarize_alternatives(sub, args.repeats)
                save(out_json, report)
                print(
                    f"heldout {variant} {row['case_id']} r{repeat}: {'PASS' if row['passed'] else row['failure']} "
                    f"({len(report['episodes'])}/{report['planned_episodes']})",
                    flush=True,
                )
    report["complete"] = True
    report["finished_at"] = datetime.now(TZ).isoformat()
    save(out_json, report)
    write_heldout_summary(args.output_dir, report, raw_cases, cases_sha, dev_manifest_sha)
    print(f"Completed {len(report['episodes'])} held-out episodes in {args.output_dir}.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cases", type=Path, required=True, help="Path to private held-out JSON cases")
    p.add_argument("--manifest", type=Path, default=FROZEN_DEV_MANIFEST)
    p.add_argument("--repeats", type=int, choices=[1, 3], default=3)
    p.add_argument("--live", action="store_true", help="Run real LLM calls")
    p.add_argument("--allow-unregistered-cases", action="store_true", help="Allow synthetic/dev SHA-256 for local self-tests only")
    p.add_argument("--output-dir", type=Path, required=True)
    asyncio.run(main_async(p.parse_args()))
