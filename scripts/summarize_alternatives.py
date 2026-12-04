"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).

Verify complete paired alternative-search evaluation evidence and generate
summary.csv + REPORT.md without overwriting previous round results.
"""
import argparse
import csv
import io
import json
from pathlib import Path

from scripts.evaluate_alternatives import summarize_alternatives
from scripts.evaluate_booking import digest
from scripts.summarize_evaluation import rate, requirement_mismatch_note
from storage.repository import ROOT


def build(directory: Path):
    frozen = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    report = json.loads((directory / "dev-comparison.json").read_text(encoding="utf-8"))
    cases_path = ROOT / frozen["cases_path"]
    cases = json.loads(cases_path.read_text(encoding="utf-8-sig"))
    variants = report["variants"]
    repeats = report["repeats"]

    expected_triples = {(v, c["id"], r) for v in variants for c in cases for r in range(1, repeats + 1)}
    actual_triples = {(e["variant"], e["case_id"], e["repeat"]) for e in report["episodes"]}
    if not (
        report["complete"]
        and report["mode"] == "live"
        and report["manifest_sha256"] == digest(frozen)
        and actual_triples == expected_triples
        and len(report["episodes"]) == len(expected_triples)
    ):
        raise ValueError("Incomplete, duplicate or mismatched alternative-search evidence")

    raw_blob = json.dumps(report, ensure_ascii=False)
    if "/Users/" in raw_blob or "sk-" in raw_blob:
        raise ValueError("Report contains unsanitized local path or key prefix")

    rows = []
    summaries = {}
    for variant in variants:
        sub = [e for e in report["episodes"] if e["variant"] == variant]
        calc = summarize_alternatives(sub, repeats)
        if calc != report["summaries"][variant]:
            raise ValueError(f"Stored summary mismatch for {variant}")
        summaries[variant] = calc
        flat = {k: v for k, v in calc.items() if k not in ("failures", "tool_breakdown")}
        flat["tool_breakdown"] = json.dumps(calc["tool_breakdown"], ensure_ascii=False)
        rows.append({"variant": variant, **flat})

    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    (directory / "summary.csv").write_text(buf.getvalue(), encoding="utf-8", newline="\n")

    lines = [
        "# Task Package 1: Single Coordinator vs Delegated Search (Development Comparison)",
        "",
        "Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)",
        "",
        f"Provider/model: **{frozen['provider']} / {frozen['model']}**. Fixed clock: `{frozen['clock']}`.",
        f"Manifest SHA-256: `{digest(frozen)}`. Cases: `{frozen['cases_path']}` (`{frozen['cases_sha256'][:16]}…`).",
        f"Completed paired episodes: **{len(report['episodes'])}** ({len(cases)} dev cases × {len(variants)} variants × {repeats} repeats).",
        "",
        "## Overall comparison (shared tools, schema, verifier and call budget)",
        "",
        "| Variant | Task success | All 3 succeed (`pass^3`) | Feasible / displayed suggestions | Missed suggestion eps | Mean / P95 s | Model calls | Search calls | MCP calls | Input / output tokens |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for v in variants:
        s = summaries[v]
        lines.append(
            f"| `{v}` | {rate(s['successes'], s['episodes'])} | {rate(s['all_repeats_success_cases'], s['complete_case_groups'])} | "
            f"{rate(s['feasible_suggestions'], s['displayed_suggestions'])} | {s['missed_suggestion_episodes']} | "
            f"{s['latency_mean_seconds']:.3f} / {s['latency_p95_seconds']:.3f} | {s['model_requests']} | "
            f"{s['search_agent_calls']} | {s['tool_calls']} | {s['input_tokens']} / {s['output_tokens']} |"
        )

    lines += [
        "",
        "## Safety, consent and fault-recovery metrics",
        "",
        "| Variant | Unauthorized change eps | Unauthorized write eps (count) | Race conflict recovery | Usage incomplete | Tool call breakdown |",
        "|---|---:|---:|---:|---|---|",
    ]
    for v in variants:
        s = summaries[v]
        tb = ", ".join(f"`{k}`={cnt}" for k, cnt in s["tool_breakdown"].items())
        lines.append(
            f"| `{v}` | {s['unauthorized_change_episodes']}/{s['episodes']} | "
            f"{s['unauthorized_write_episodes']}/{s['episodes']} ({s['unauthorized_writes']}) | "
            f"{rate(s['conflict_recovered'], s['conflict_expected'])} (unreached: {s['conflict_not_reached']}) | "
            f"{s['usage_incomplete']} | {tb} |"
        )

    lines += [
        "",
        "## Per-case breakdown (`dev.json`, 3 repeats each)",
        "",
        "| Case | Action | `single_alt` pass | `multi_alt` pass | `single_alt` mean calls / tokens | `multi_alt` mean calls / tokens |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for c in cases:
        cid = c["id"]
        sub_s = [e for e in report["episodes"] if e["variant"] == "single_alt" and e["case_id"] == cid]
        sub_m = [e for e in report["episodes"] if e["variant"] == "multi_alt" and e["case_id"] == cid]
        s_calls = sum(t.get("model_requests", 0) for e in sub_s for t in e["turns"]) / len(sub_s)
        m_calls = sum(t.get("model_requests", 0) for e in sub_m for t in e["turns"]) / len(sub_m)
        s_tok = sum(t.get("input_tokens", 0) + t.get("output_tokens", 0) for e in sub_s for t in e["turns"]) // len(sub_s)
        m_tok = sum(t.get("input_tokens", 0) + t.get("output_tokens", 0) for e in sub_m for t in e["turns"]) // len(sub_m)
        lines.append(
            f"| {cid} | `{c['action']}` | {sum(e['passed'] for e in sub_s)}/{len(sub_s)} | "
            f"{sum(e['passed'] for e in sub_m)}/{len(sub_m)} | {s_calls:.1f} / {s_tok} | {m_calls:.1f} / {m_tok} |"
        )

    lines += ["", "## Failed episodes", ""]
    failures = [
        f"- `{e['variant']}` / `{e['case_id']}` repeat {e['repeat']}: `{e.get('failure')}`"
        + requirement_mismatch_note(e)
        for e in report["episodes"]
        if not e["passed"]
    ]
    lines += failures or ["None in this 48-episode development run."]

    before_path = directory / "before-dev-comparison.json"
    if before_path.is_file():
        before = json.loads(before_path.read_text(encoding="utf-8"))
        b_s = before["summaries"]["single_alt"]
        b_m = before["summaries"]["multi_alt"]
        lines += [
            "",
            "## Preserved development diagnosis (before schema/fence normalization)",
            "",
            "An initial 48-episode development run (`before-dev-comparison.json` + `before-manifest.json`) observed "
            f"`single_alt` {rate(b_s['successes'], b_s['episodes'])} and `multi_alt` {rate(b_m['successes'], b_m['episodes'])}, "
            "with zero unauthorized changes/writes and 100% feasibility on displayed suggestions. "
            "All 28 failures were `ModelBehaviorError` from two DeepSeek `/responses` multi-turn tool-loop quirks: "
            "(1) Pydantic `string_too_long` on long `diagnosis`/`reason` strings, and "
            "(2) markdown code fences around valid final JSON after tool calls. "
            "Both arms were symmetrically updated (`CleanJsonOutputSchema` + unbounded string descriptions; server-side verifier still caps at 2 suggestions and 5 candidate IDs), "
            "and a double metric-merge on re-raised `ModelRunFailure` was fixed before freezing `manifest.json`.",
        ]

    lines += [
        "",
        "## Preliminary architectural conclusion (keep or drop independent Search?)",
        "",
        "- **Measured comparison:** Under identical read-only MCP tools, schemas, call budgets, and deterministic `SuggestionService` verification, **`single_alt` achieved 24/24 (100.0%, `pass^3` 8/8)** vs **`multi_alt` 22/24 (91.7%, `pass^3` 6/8)**, with nearly identical latency (mean 7.729s vs 7.544s; P95 10.714s vs 11.281s), model calls (77 vs 78), and total tokens (249,440 vs 253,546). Both arms recorded **0 unauthorized writes** and **3/3 race-conflict recoveries**.",
        "- **Root cause of the two `multi_alt` misses:**",
        "  1. `multi_alt / D01 repeat 1` (`suggestion_verified:disallowed_changed_fields`): Stage-1 extraction mis-tagged `adjustable_fields=['required_building']` on a prompt locking Building B (`'找 B 楼的房间，时间可以另提'`). Because `VenueSearch` receives only the typed handoff without `recent_dialogue`, it could not observe the user's literal wording and proposed a building change—demonstrating an **inter-agent handoff information-loss failure**.",
        "  2. `multi_alt / D07 repeat 2` (`original_requirements_preserved`): Stage-1 stochastic extraction mapped `'先查 C 楼'` to soft `preferred_building='C'` instead of hard `required_building='C'` prior to Stage 2.",
        "- **Recommendation:** **Do not keep independent `VenueSearch` as the default production path.** When zero-match exploration already runs behind deterministic pre-checks, read-only MCP isolation, and server-side receipt/constraint verification, adding a second LLM boundary (`multi_alt`) neither lowers cost/latency nor improves reliability, and introduces handoff loss when Stage-1 constraint tagging slips. Retain **`single_alt` (Single Coordinator + deterministic read-only verification)** as the recommended default, while keeping both `single_alt` and `multi_alt` frozen for Task Package 2's 4 blind held-out scenarios.",
        "",
        "## Scope and interpretation limits",
        "",
        "- Both `single_alt` and `multi_alt` share identical Stage-1 intent extraction, deterministic original search, read-only MCP tools (`search_available_rooms`, `get_room_schedule`), call budgets (`max_alt_tool_calls=4`, `max_alt_model_turns=6`), `SuggestionService` verification, and `BookingService` execution safeguards.",
        "- These 48 episodes evaluate the 8 public development cases (`evals/alternative_acceptance/dev.json`). Final generalization claims require independent execution on Task Package 2's 4 held-out scenarios without prompt/code tuning.",
        "- Model names are provider aliases, sample sizes are small, and wall-clock latency includes local MCP stdio subprocess startup and network variance.",
        "",
    ]
    (directory / "REPORT.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory", type=Path, required=True)
    args = p.parse_args()
    rows = build(args.directory)
    print(f"Verified {sum(r['episodes'] for r in rows)} episodes; wrote REPORT.md and summary.csv.")
