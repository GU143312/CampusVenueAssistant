"""Gu LanTian (1230003640), Sun HaoJun (1230017538), Liu Chang (1230003652).
Separate paired regression and new development/held-out protocol; no V1 overwrites.
"""
import argparse
import asyncio
import json
import hashlib
import zipfile
from datetime import datetime
from pathlib import Path

from domain.query_service import TZ
from evals.round2_cases import NEW_CASES, REGRESSIONS
from scripts.evaluate_booking import digest, episode, manifest, save, summarize
from storage.repository import ROOT


def fingerprint():
    runtime = manifest()
    runtime["sources"] = {name: hashlib.sha256((ROOT / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                          for name in runtime["sources"]}
    return {"runtime": runtime, "new_cases_sha256": digest(NEW_CASES), "regressions_sha256": digest(REGRESSIONS),
            "source_hashing": "sha256_lf_normalized",
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            "model_policy": {"deepseek_reasoning": "none", "automatic_retries": 0, "max_output_tokens": 1200},
            "protocol": "campus-eval-v2", "repetitions": 3}


async def run(args):
    frozen = json.loads(args.manifest.read_text(encoding="utf-8"))
    if frozen != fingerprint():
        raise ValueError("Frozen sources/configuration changed")
    cases = REGRESSIONS if args.phase.startswith("regression") else [c for c in NEW_CASES if c["split"] == args.phase]
    if args.phase == "heldout":
        if not args.dev_report:
            raise ValueError("Require a matching completed development report")
        dev = json.loads(args.dev_report.read_text(encoding="utf-8"))
        expected = {(c["id"], r) for c in NEW_CASES if c["split"] == "dev" for r in (1, 2, 3)}
        actual = {(r["case_id"], r["repeat"]) for r in dev["episodes"]}
        if not (dev["complete"] and dev["manifest_sha256"] == digest(frozen) and dev["variant"] == args.variant
                and dev["phase"] == "dev" and actual == expected and len(dev["episodes"]) == len(expected)):
            raise ValueError("Development report is incomplete/mismatched")
    if args.output.exists():
        raise ValueError("Use a new output path")
    report = {"protocol": "campus-eval-v2", "manifest_sha256": digest(frozen), "phase": args.phase,
              "variant": args.variant, "repeats": 3, "planned_episodes": len(cases) * 3,
              "started_at": datetime.now(TZ).isoformat(), "complete": False, "episodes": []}
    for repeat in (1, 2, 3):
        for case in cases:
            row = await episode(case, args.variant, repeat)
            report["episodes"].append(row)
            report["summary"] = summarize(report["episodes"], 3)
            save(args.output, report)
            print(f"{args.phase}/{args.variant}/{case['id']} r{repeat}: {'PASS' if row['passed'] else row['failure']} [{len(report['episodes'])}/{report['planned_episodes']}]", flush=True)
    report.update(complete=True, finished_at=datetime.now(TZ).isoformat())
    save(args.output, report)
    print(json.dumps(report["summary"]), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--freeze", type=Path)
    p.add_argument("--manifest", type=Path)
    p.add_argument("--phase", choices=["regression-before", "regression-after", "dev", "heldout"])
    p.add_argument("--variant", choices=["history", "state", "multi"], default="state")
    p.add_argument("--output", type=Path)
    p.add_argument("--dev-report", type=Path)
    p.add_argument("--live", action="store_true")
    args = p.parse_args()
    if args.freeze:
        if args.freeze.exists() or args.freeze.with_suffix('.sources.zip').exists():
            p.error("Do not overwrite manifests")
        frozen = fingerprint()
        save(args.freeze, frozen)
        with zipfile.ZipFile(args.freeze.with_suffix('.sources.zip'), 'w', zipfile.ZIP_DEFLATED) as archive:
            for name in frozen['runtime']['sources']:
                archive.write(ROOT / name, name)
            archive.write(Path(__file__), 'scripts/evaluate_round2.py')
        print("Frozen round 2 manifest; no model calls.")
    elif args.live and args.manifest and args.phase and args.output:
        asyncio.run(run(args))
    else:
        p.error("Use --freeze or explicit --live with manifest, phase and output")
