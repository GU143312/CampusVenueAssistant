"""Recompute public metrics and check roster and receipt integrity using only aggregate-safe data."""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
from statistics import median
import sys

from protocol import CASES, PROJECTS, ELIGIBLE_TURNS, schedule


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",",":")).encode()).hexdigest()


def latency(values):
    times = sorted(v for v in values if v is not None)
    return {"n":len(times), "median_ms":median(times) if times else None,
            "p95_ms":times[math.ceil(0.95*len(times))-1] if times else None}


def turns_summary(turns):
    calls = [t for t in turns if t["calls"]]
    result = {"turns":len(turns), "eligible":sum(t["eligible"] for t in turns),
              "framework_requests":sum(t["attempts"] for t in turns), "calls":sum(t["calls"] for t in turns),
              "clarification_turns":sum(t["clarification"] for t in turns),
              "questions":sum(t["questions"] for t in turns),
              "errors":dict(Counter(err for t in turns for err in t["errors"])),
              "upstream_status_counts":dict(Counter(str(t["upstream_status"]) for t in calls)),
              "latency":latency(t["elapsed_ms"] for t in turns),
              "provider_latency":latency(t["transport_ms"] for t in calls)}
    for name in ("prompt_tokens","completion_tokens","total_tokens"):
        present = [t[name] for t in calls if t[name] is not None]
        result[name] = sum(present) if len(present) == len(calls) and calls else None
        result[name+"_observed_calls"] = len(present)
        result[name+"_observed_sum"] = sum(present) if present else None
    return result


def summarize(rows):
    turns = [t for r in rows for t in r["turns"]]
    return {"episodes":len(rows), "completed":sum(r["complete"] for r in rows),
            "successes":sum(r["success"] for r in rows),
            "episode_latency":latency(r.get("elapsed_ms") for r in rows),
            "episode_errors":dict(Counter(err for r in rows for err in r["errors"])),
            "all_turns":turns_summary(turns),
            "extraction_turns":turns_summary([t for t in turns if t["eligible"]]),
            "shared_only_turns":turns_summary([t for t in turns if not t["eligible"]])}


def assemble(manifest, rows):
    roster = [(r["case"],r["repeat"],r["route"]) for r in rows]
    if roster != list(schedule()) or "finished" not in manifest:
        raise ValueError("incomplete or misordered roster")
    parity = manifest["paired_prompt_comparisons"]
    if [(p["case"],p["repeat"],len(p["equal"])) for p in parity] != [
            (case,repeat,ELIGIBLE_TURNS[case]) for case,repeat,_ in roster[::2]]:
        raise ValueError("missing paired prompt comparison")
    for r in rows:
        turns = r["turns"]
        passed = (r["complete"] and not r["errors"] and bool(r["checks"]) and
                  all(c["passed"] for c in r["checks"]) and not any(t["errors"] for t in turns))
        if (passed != r["success"] or any(t["calls"] != t["attempts"] * (manifest["mode"] == "live")
                or not 0 <= t["attempts"] <= int(t["eligible"]) for t in turns)):
            raise ValueError("inconsistent success or call receipt")
        if r["complete"] and sum(t["eligible"] for t in turns) != ELIGIBLE_TURNS[r["case"]]:
            raise ValueError("eligible turn missing from completed episode")
    metrics = {route:summarize([r for r in rows if r["route"] == route]) for route in PROJECTS}
    pairs = Counter()
    for a,b in zip(rows[::2], rows[1::2], strict=True):
        passed = sorted(r["route"] for r in (a,b) if r["success"])
        pairs["+".join(passed) or "neither"] += 1
    by_case = {case:{route:sum(r["success"] for r in rows if r["case"] == case and r["route"] == route)
                     for route in PROJECTS} for case in CASES}
    receipts = [{"ordinal":i, "sha256":digest(r), **r} for i,r in enumerate(rows,start=1)]
    return {"run":manifest, "summary":summarize(rows), "routes":metrics, "case_successes":by_case,
            "paired_successes":dict(pairs), "receipts":receipts}


def report(out):
    manifest = json.loads((out/"run.json").read_text())
    rows = [json.loads((out/f"{n:02}.json").read_text()) for n in range(1,43)]
    evidence = assemble(manifest, rows)
    (out/"evidence.json").write_text(json.dumps(evidence, ensure_ascii=True, indent=2)+"\n")
    print(f"{manifest['mode']} | {evidence['summary']['successes']}/42 successful | "
          f"{evidence['summary']['all_turns']['calls']} external calls | {manifest['elapsed_seconds']} s")


def verify(file):
    evidence = json.loads(file.read_text())
    rows = [{k:v for k,v in receipt.items() if k not in ("ordinal","sha256")}
            for receipt in evidence["receipts"]]
    if assemble(evidence["run"], rows) != evidence:
        raise ValueError("receipt, aggregate, or sequence mismatch")
    print("Verified 42 distinct scheduled receipts and recomputed all metrics.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
