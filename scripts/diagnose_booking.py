"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).
Development-only reproduction of previously observed failures. Never a held-out score.
"""
import argparse
import asyncio
import json
import os
from datetime import datetime
from pathlib import Path

from agent_layer.dialogue import interpret
from agent_layer.diagnostics import ModelRunFailure
from evals.cases import BASE, CASES, FULL
from scripts.evaluate_booking import manifest, save
from domain.query_service import TZ


async def run(args):
    if args.output.exists():
        raise ValueError("Output exists; preserve earlier evidence")
    os.environ["CAMPUS_NOW"] = "2026-12-03T09:00:00+08:00"
    cases = {c["id"]: c["steps"][0]["text"] for c in CASES if c["id"] in ("d18", "d20", "h04")}
    cases["cancel"] = "Please cancel booking booking_0123456789abcdef01234567."
    report = {"kind": "development_diagnostic_not_heldout", "started_at": datetime.now(TZ).isoformat(),
              "manifest": manifest(), "planned_requests": len(cases) * args.repeats, "complete": False, "requests": []}
    for rep in range(args.repeats):
        for cid, message in cases.items():
            state = {"requirements": BASE if cid == "cancel" else {},
                     "history": ([{"role": "user", "content": FULL}] if cid == "cancel" else []) + [{"role": "user", "content": message}]}
            row = {"case": cid, "repeat": rep + 1}
            try:
                parsed, metrics = await interpret(message, state)
                row.update(passed=True, metrics=metrics)
            except ModelRunFailure as exc:
                row.update(passed=False, metrics=exc.metrics)
            report["requests"].append(row)
            save(args.output, report)
            print(f"{cid} r{rep + 1}: {row['metrics'].get('error_type', 'parsed')} clarification={row['metrics'].get('has_clarification')} diagnostics={json.dumps(row['metrics'].get('model_diagnostics'))}", flush=True)
    report["complete"] = True
    save(args.output, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=8)
    args = parser.parse_args()
    asyncio.run(run(args))
