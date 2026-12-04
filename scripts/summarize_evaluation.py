"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).
Generate reviewable tables only from complete, paired evaluation evidence.
"""
import argparse
import csv
import io
import json
from pathlib import Path

from agent_layer.dialogue import RequirementValues
from evals.cases import CASES
from scripts.evaluate_booking import digest, summarize


def rate(numerator, denominator):
    return f"{numerator}/{denominator} ({numerator / denominator:.1%})" if denominator else "N/A (0 eligible)"


def requirement_mismatch_note(row):
    """Render only canonical schema names, including when reading external report JSON."""
    fields = row.get("requirement_mismatch_fields")
    if not isinstance(fields, list):
        return ""
    names = sorted(name for name in RequirementValues.model_fields if name in fields)
    return " (fields: " + ", ".join(names) + ")" if names else ""


def build(directory):
    frozen = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    rows, failures = [], []
    fingerprints = digest(frozen)
    for split in ("dev", "heldout"):
        expected_ids = {c["id"] for c in CASES if c["split"] == split}
        for variant in ("history", "state", "multi"):
            report = json.loads((directory / f"{split}-{variant}.json").read_text(encoding="utf-8"))
            episodes = report["episodes"]
            pairs = {(r["case_id"], r["repeat"]) for r in episodes}
            expected_pairs = {(cid, rep) for cid in expected_ids for rep in (1, 2, 3)}
            if not (report["complete"] and report["split"] == split and report["variant"] == variant and
                    report["manifest_sha256"] == fingerprints and report["repeats"] == 3 and
                    pairs == expected_pairs and len(episodes) == len(expected_pairs)):
                raise ValueError(f"Incomplete, duplicate or mismatched evidence: {split}-{variant}")
            metrics = summarize(episodes, 3)
            if metrics != report["summary"]:
                raise ValueError("Stored summary does not match episode evidence")
            rows.append({"split": split, "variant": variant, **{k: v for k, v in metrics.items() if k != "failures"}})
            for row in episodes:
                if not row["passed"]:
                    errors = sorted({t["error_type"] for t in row["turns"] if "error_type" in t})
                    detail = f" ({', '.join(errors)})" if errors else ""
                    failures.append(f"- {split}/{variant}/{row['case_id']} repeat {row['repeat']}: `{row['failure']}`{detail}"
                                    + requirement_mismatch_note(row))
    csv_buffer = io.StringIO(newline="")
    writer = csv.DictWriter(csv_buffer, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    (directory / "summary.csv").write_text(csv_buffer.getvalue(), encoding="utf-8", newline="\n")
    text = ["# D4–D5 measured results", "", "Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)", "",
            f"Provider/model: **{frozen['provider']} / {frozen['model']}**. Fixed clock: `{frozen['clock']}`.",
            f"Manifest SHA-256: `{fingerprints}`. All six reports complete: **270 episodes**.", "",
            "| Split | Variant | Task success | All 3 succeed | Mean s | P95 s | Reported model calls | Input tokens | Output tokens |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        text.append(f"| {r['split']} | {r['variant']} | {rate(r['successes'], r['episodes'])} | "
                    f"{rate(r['all_repeats_success_cases'], r['complete_case_groups'])} | {r['latency_mean_seconds']:.3f} | "
                    f"{r['latency_p95_seconds']:.3f} | {r['model_requests']} | {r['input_tokens']} | {r['output_tokens']} |")
    text += ["", "| Split | Variant | Invalid proposals | Invalid displayed | Invalid executed | Unauthorized writes | Conflict recovery | MCP calls (including probes) |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        text.append(f"| {r['split']} | {r['variant']} | {rate(r['invalid_proposed_candidates'], r['proposed_candidates'])} | "
                    f"{rate(r['invalid_displayed_candidates'], r['displayed_candidates'])} | {rate(r['invalid_executed_bookings'], r['confirmed_bookings'])} | "
                    f"{r['unauthorized_writes']} | {rate(r['conflict_recovered'], r['conflict_expected'])} | {r['tool_calls']} ({r['harness_probe_calls']} probes) |")
    incomplete = [r['split'] + '/' + r['variant'] for r in rows if r['usage_incomplete']]
    text += ["", "Usage completeness: " + ("**incomplete** in " + ", ".join(incomplete) +
             ". Requests whose model output raised an error may lack token/request usage; reported totals are lower bounds, not billing totals."
             if incomplete else "all recorded operations reported usage without a captured model/orchestration error."),
             "", "## Failures", "", *(failures or ["No failed episodes in this frozen run."]), "",
             "## Interpretation limits", "", "These are synthetic short workflows with shared deterministic safety checks. "
             "Zero observed violations is not a safety guarantee. Similar success rates do not prove equivalence; "
             "additional Search model calls cannot be justified as a quality improvement without a measured benefit. "
             "The configured model is an alias, not a guaranteed immutable checkpoint. Timing includes fixture/MCP overhead "
             "and concurrent-process contention. No statistical significance claim is made.", "",
             "See [the full protocol](../../README.md) for metrics, frozen split rules, reproduction commands and unmeasured boundaries.", ""]
    (directory / "REPORT.md").write_text("\n".join(text), encoding="utf-8")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    rows = build(args.directory)
    print(f"Verified {sum(r['episodes'] for r in rows)} episodes; wrote REPORT.md and summary.csv.")
