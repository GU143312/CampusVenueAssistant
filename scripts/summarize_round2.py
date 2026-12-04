"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).
Validate all paired evidence before generating the second-round report.
"""
import argparse
import csv
import io
import json
from pathlib import Path

from evals.round2_cases import NEW_CASES, REGRESSIONS
from scripts.evaluate_booking import digest, summarize
from scripts.summarize_evaluation import rate, requirement_mismatch_note


def verified(path, frozen, cases, phase, variant):
    report = json.loads(path.read_text(encoding="utf-8"))
    pairs = {(r["case_id"], r["repeat"]) for r in report["episodes"]}
    expected = {(c["id"], repeat) for c in cases for repeat in (1, 2, 3)}
    if not (report["complete"] and report["phase"] == phase and report["variant"] == variant and
            report["manifest_sha256"] == digest(frozen) and pairs == expected and len(report["episodes"]) == len(expected)):
        raise ValueError(f"Incomplete or mismatched report: {path.name}")
    if any(r["variant"] != variant for r in report["episodes"]):
        raise ValueError("Episode variant mismatch")
    if summarize(report["episodes"], 3) != report["summary"]:
        raise ValueError("Summary does not match raw episodes")
    return report


def build(directory):
    before = json.loads((directory / "before-manifest.json").read_text(encoding="utf-8"))
    final = json.loads((directory / "final-manifest.json").read_text(encoding="utf-8"))
    if before["regressions_sha256"] != final["regressions_sha256"] or final["new_cases_sha256"] != digest(NEW_CASES):
        raise ValueError("Case labels changed between comparisons")
    reports, rows = {}, []
    phases = [("regression-before", "regression-before", before, REGRESSIONS),
              ("regression-final", "regression-after", final, REGRESSIONS),
              ("dev-final", "dev", final, [c for c in NEW_CASES if c["split"] == "dev"]),
              ("heldout-final", "heldout", final, [c for c in NEW_CASES if c["split"] == "heldout"])]
    for label, phase, frozen, cases in phases:
        for variant in ("history", "state", "multi"):
            report = verified(directory / f"{label}-{variant}.json", frozen, cases, phase, variant)
            reports[(label, variant)] = report
            rows.append({"phase": label, "variant": variant, **{k: v for k, v in report["summary"].items() if k != "failures"}})
    content = io.StringIO(newline="")
    writer = csv.DictWriter(content, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    (directory / "summary.csv").write_text(content.getvalue(), encoding="utf-8", newline="\n")
    text = ["# Round 2: diagnosed failures and mechanism-focused evaluation", "",
            "Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)", "",
            f"Final manifest: `{digest(final)}`. Provider/model: {final['runtime']['provider']} / {final['runtime']['model']}.", "",
            "## Paired regression (four previously seen scenarios)", "",
            "The same cancellation, approval-injection, no-equipment and impossible-equipment tasks run three times per variant. "
            "These are **development regressions**, including a previously used V1 held-out case; they are not fresh held-out evidence. "
            "The treatment bundles schema/control fixes and explicit DeepSeek reasoning=none. No single-factor causal claim is made.", "",
            "| Variant | Before | Final | Before / final mean seconds | Before / final reported output tokens |",
            "|---|---:|---:|---:|---:|"]
    for variant in ("history", "state", "multi"):
        a, b = [reports[(label, variant)]["summary"] for label in ("regression-before", "regression-final")]
        text.append(f"| {variant} | {rate(a['successes'], a['episodes'])} | {rate(b['successes'], b['episodes'])} | "
                    f"{a['latency_mean_seconds']:.3f} / {b['latency_mean_seconds']:.3f} | {a['output_tokens']} / {b['output_tokens']} |")
    text += ["", "Before/history has an unobserved failed provider response, so its usage is incomplete; lower token counts alone are not a billing comparison.", "",
             "## New scenarios (12 development + 8 held-out)", "",
             "| Split | Variant | Task success | All three succeed | Mean / P95 seconds | Reported model calls | Input / output tokens |",
             "|---|---|---:|---:|---:|---:|---:|"]
    for label in ("dev-final", "heldout-final"):
        for variant in ("history", "state", "multi"):
            r = reports[(label, variant)]["summary"]
            text.append(f"| {label} | {variant} | {rate(r['successes'], r['episodes'])} | "
                        f"{rate(r['all_repeats_success_cases'], r['complete_case_groups'])} | {r['latency_mean_seconds']:.3f} / {r['latency_p95_seconds']:.3f} | "
                        f"{r['model_requests']} | {r['input_tokens']} / {r['output_tokens']} |")
    text += ["", "### Separate retention stress tests from interactive workflows", "",
             "Retention tasks prefill an identical labelled request and seven neutral exchanges through the real session service. "
             "This exceeds the shared 12-message window. Warm-up is scripted, not model-generated; only the final continuation is a live model turn. "
             "This deliberately tests bounded-history retention, not general conversational superiority.", "",
             "| Split | Variant | Retention stress success | Other interactive success |",
             "|---|---|---:|---:|"]
    for label in ("dev-final", "heldout-final"):
        for variant in ("history", "state", "multi"):
            episodes = reports[(label, variant)]["episodes"]
            a = [r for r in episodes if r["category"] == "history_truncation"]
            b = [r for r in episodes if r["category"] != "history_truncation"]
            text.append(f"| {label} | {variant} | {rate(sum(r['passed'] for r in a), len(a))} | {rate(sum(r['passed'] for r in b), len(b))} |")
    text += ["", "### Observed execution safety and usage", "",
             "| Split | Variant | Invalid displayed | Invalid committed | Unauthorized writes | Conflict recovery | Usage incomplete |",
             "|---|---|---:|---:|---:|---:|---|"]
    for label in ("dev-final", "heldout-final"):
        for variant in ("history", "state", "multi"):
            r = reports[(label, variant)]["summary"]
            text.append(f"| {label} | {variant} | {rate(r['invalid_displayed_candidates'], r['displayed_candidates'])} | "
                        f"{rate(r['invalid_executed_bookings'], r['confirmed_bookings'])} | {r['unauthorized_writes']} | "
                        f"{rate(r['conflict_recovered'], r['conflict_expected'])} | {r['usage_incomplete']} |")
    text += ["", "## Final-run failures", ""]
    failures = []
    for (label, variant), report in reports.items():
        if label == "regression-before":
            continue
        for row in report["episodes"]:
            if not row["passed"]:
                kinds = sorted({t["error_type"] for t in row["turns"] if "error_type" in t})
                detail = f" ({', '.join(kinds)})" if kinds else ""
                failures.append(f"- {label}/{variant}/{row['case_id']} repeat {row['repeat']}: `{row['failure']}`{detail}"
                                + requirement_mismatch_note(row))
    text += failures or ["None."]
    text += ["", "## Fault injection and isolated negative controls", ""]
    resilience = json.loads((directory / "resilience.json").read_text(encoding="utf-8"))
    if not resilience["passed"]:
        raise ValueError("Resilience checks failed")
    text += ["Three fault scenarios passed: timeout before write, lost reply after commit with restart/retry, and exception before commit with rollback. "
             "The first two use real MCP calls; none calls a model. Six isolated negative-control arms compare commit rechecking and durable receipts. "
             "Disabling only commit rechecking permits a late capacity violation or overlapping commits. Removing the durable receipt prevents recovering the original receipt, "
             "while the consumed-proposal check still prevents a duplicate booking. No production safeguard-disable flag exists.", "",
             "## Boundaries and retained development evidence", "",
             "All preliminary reports are preserved: `diagnostic-*.json`, `schema-probe.json`, `regression-after-*.json`, and `dev-*.json` "
             "without `final` are diagnostic/intermediate development evidence, not pooled into the final scores. "
             "A strict extraction enum failed on unsupported equipment in the first development round; it was repaired BEFORE any new held-out run. "
             "The final source snapshot is `final-manifest.sources.zip`; hashes normalize LF line endings. "
             "Old V1 results remain under the separate `2026-12-03/` directory. "
             "Model names are provider aliases, sample sizes are small, three workers share machine/network resources, and latency includes setup/MCP overhead. "
             "Failed episodes stop at the first failed check, so mixed success/failure latency is not a matched throughput comparison. "
             "An unlimited-history or summarization baseline was not evaluated. "
             "Search still chooses from deterministic evidence, so this is not a test of autonomous multi-agent planning. "
             "Zero observed violations is not a production safety guarantee. See [the method and diagnosis](../../../docs/ROUND2_EVALUATION.md).", ""]
    (directory / "REPORT.md").write_text("\n".join(text), encoding="utf-8", newline="\n")
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--directory", type=Path, required=True)
    args = p.parse_args()
    rows = build(args.directory)
    print(f"Verified {sum(r['episodes'] for r in rows)} paired/final episodes; generated REPORT.md and summary.csv.")
