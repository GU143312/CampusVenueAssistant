"""Run the registered schedule. A new output directory reserves one attempt per slot."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from protocol import BASE, MODEL, NOW, ORIGIN, PROJECTS, ROOT, TAG, ELIGIBLE_TURNS, schedule


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def drift_check(freeze, published=False):
    if not freeze or len(freeze) != 40 or any(c not in "0123456789abcdef" for c in freeze):
        raise SystemExit("Supply the full published freeze commit.")
    if command("git","rev-parse",freeze+"^") != BASE or command("git","merge-base",freeze,"HEAD") != freeze:
        raise SystemExit("Freeze must descend directly from the base and be an ancestor of this checkout.")
    allowed = {"evaluation/paired/results/"+f for f in ("offline.json","live.json","RESULTS.md")}
    if set(command("git","diff","--name-only",freeze,"HEAD").splitlines()) - allowed:
        raise SystemExit("Frozen tree changed outside the three result files.")
    if command("git","status","--porcelain","--untracked-files=all"):
        raise SystemExit("Freeze verification requires a clean checkout. Use work/ for local output.")
    if published:
        ref = "refs/tags/" + TAG
        if command("git","ls-remote","--exit-code","origin",ref).split() != [freeze, ref]:
            raise SystemExit("Published freeze does not match the requested commit.")


def verify_environments():
    for route, project in PROJECTS.items():
        args = ["uv","sync","--locked","--offline","--check","--project",str(ROOT/project),"--python","3.12.16"]
        if route == "langchain":
            args.extend(["--extra","dev"])
        subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def credential():
    value = os.getenv("DEEPSEEK_API_KEY", "").strip()
    file = Path.home()/".config/campus-venue/deepseek.key"
    if not value and file.is_file():
        value = file.read_text(encoding="utf-8").strip()
    if not value or any(c.isspace() for c in value):
        raise SystemExit("Approved local DeepSeek credential is unavailable.")
    return value


def child_env(db, key):
    env = {k: os.environ[k] for k in ("PATH", "HOME", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR",
                                      "LOCALAPPDATA", "USERPROFILE") if k in os.environ}
    return {**env, "CAMPUS_DB":str(db), "AGENT_DB_PATH":str(db), "CAMPUS_NOW":NOW,
            "CAMPUS_MODEL":MODEL, "CAMPUS_MODEL_BASE_URL":ORIGIN, "DEEPSEEK_API_KEY":key,
            "CAMPUS_HYBRID_LLM":"1", "CAMPUS_HYBRID_PAIRED_EVAL":"1",
            "AGENT_ENABLE_LLM":"0", "CAMPUS_RULE_RETRIEVAL":"off",
            "CAMPUS_PREFERENCE_MEMORY":"0", "LANGSMITH_TRACING":"false", "LANGCHAIN_TRACING_V2":"false",
            "OPENAI_AGENTS_DISABLE_TRACING":"1", "OPENAI_DEFAULT_MODEL":MODEL,
            "PYTHONUTF8":"1", "PYTHONHASHSEED":"0", "PYTHONNOUSERSITE":"1"}


def execute(case, repeat, route, mode, key, target):
    project = ROOT/PROJECTS[route]
    exe = project/".venv"/("Scripts/python.exe" if os.name == "nt" else "bin/python")
    with tempfile.TemporaryDirectory(prefix="paired-episode-") as tmp:
        child = subprocess.run([exe, Path(__file__).with_name("episode.py").resolve(),
                                route, case, str(repeat), mode, target],
                               cwd=project, env=child_env(Path(tmp)/"seed.sqlite", key),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pairing = Path(tmp)/"pairing.json"
        digests = json.loads(pairing.read_text()) if pairing.exists() else []
    if child.returncode or not target.exists():
        row = json.loads(target.read_text()) if target.exists() else dict(
            case=case, repeat=repeat, route=route, checks=[], turns=[], errors=[])
        row.update(complete=False, success=False)
        row["errors"].append("child_exit")
        target.write_text(json.dumps(row))
    return json.loads(target.read_text()), digests


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("offline","live"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--freeze", help="Full published preregistration commit (required for live).")
    args = parser.parse_args()
    if args.freeze or args.mode == "live":
        drift_check(args.freeze, published=True)
    verify_environments()
    key = credential() if args.mode == "live" else "offline-fixture"
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    manifest = dict(mode=args.mode, started=utc(), base=BASE, commit=command("git","rev-parse","HEAD"),
                    paired_prompt_comparisons=[],
                    tree=command("git","rev-parse","HEAD^{tree}"), freeze=args.freeze, episodes=42)
    if args.freeze:
        manifest["frozen_tree"] = command("git","rev-parse",args.freeze+"^{tree}")
    (out/"run.json").write_text(json.dumps(manifest, indent=2)+"\n")
    started = time.monotonic()
    for ordinal, (case, repeat, route) in enumerate(schedule(), start=1):
        if args.freeze:
            drift_check(args.freeze)
        row, marks = execute(case, repeat, route, args.mode, key, out/f"{ordinal:02}.json")
        if ordinal % 2:
            first = marks
        else:
            comparisons = []
            for index in range(ELIGIBLE_TURNS[case]):
                a = first[index] if index < len(first) else None
                b = marks[index] if index < len(marks) else None
                comparisons.append(a == b if a and b else None)
            manifest["paired_prompt_comparisons"].append(dict(case=case, repeat=repeat, equal=comparisons))
        print(f"{ordinal}/42 {route} {case} {'PASS' if row['success'] else 'FAIL'}", flush=True)
    if args.freeze:
        drift_check(args.freeze, published=True)
    manifest.update(finished=utc(), elapsed_seconds=round(time.monotonic()-started, 3))
    (out/"run.json").write_text(json.dumps(manifest, indent=2)+"\n")
    from report import report
    report(out)


if __name__ == "__main__":
    main()
