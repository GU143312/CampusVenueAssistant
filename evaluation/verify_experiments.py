"""Offline, paired experiments using each project's real HTTP and framework adapters."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = {"sdk": "subgroup_one_OpenAI_SDK", "langchain": "subgroup_two_LangChain"}
REQUEST = "12月7日18:30，2人自习半小时"


def send(client, user, session, text, version=0):
    response = client.post("/api/hybrid/message", json={
        "user_id": user, "session_id": session, "version": version,
        "message": text, "request_id": uuid.uuid4().hex,
    })
    response.raise_for_status()
    return response.json()


def measure_rules(client, mode):
    corpus = json.loads((ROOT / "database/policies.json").read_text(encoding="utf8"))
    clauses = {c["clause_id"]: c for c in corpus["clauses"]}
    cases = json.loads(Path(__file__).with_name("rule_queries.json").read_text(encoding="utf8"))
    counts = dict(top1=0, top3=0, in_scope=0, abstained=0, out_of_scope=0, verified_citations=0)
    for text, gold in cases:
        result = send(client, "fixture-user", "rule-session", "/规则 " + text)
        assert result["retrieval_mode"] == mode and not result["action"] and not result["bookings"]
        ids = []
        for hit in result["clauses"]:
            key = hit["clause_id"]
            assert hit["source"] == "database/policies.json#" + key
            assert all(hit[k] == clauses[key][k] for k in ("title", "text", "source"))
            assert hit["version"] == corpus["version"] and hit["source"] in result["message"]
            counts["verified_citations"] += 1
            ids.append(key)
        if gold:
            counts["in_scope"] += 1
            counts["top1"] += ids[:1] == [gold]
            counts["top3"] += gold in ids
        else:
            counts["out_of_scope"] += 1
            counts["abstained"] += not ids
    blocked = send(client, "fixture-user", "closing-session", "12月7日晚上9点，2人讨论两小时")
    assert blocked["kind"] == "clarify" and blocked["questions"] and not blocked["action"]
    assert blocked["clauses"][0]["clause_id"] == "P002" and blocked["fields"]["duration"] == 120
    return counts


def measure_memory(client, enabled):
    counts = dict(returning_users=0, first_choice_matches=0, restatements=0, setup_saves=0)
    for building in "BCON":
        user = "fixture-user-" + building
        # The identical ordinary preference in the prior session is never consent.
        first = send(client, user, "prior-session", REQUEST + "，优先" + building + "楼")
        assert first["candidates"][0]["building"] == building
        if enabled:
            assert send(client, user, "prior-session", "/查看偏好", first["version"])["preferences"] == {}
            saved = send(client, user, "prior-session", "/同意记住 楼栋 " + building, first["version"])
            assert saved["preferences"] == {"preferred_building": building}
            counts["setup_saves"] += 1
        current = send(client, user, "new-session", REQUEST)
        assert current["action"] and not current["bookings"] and not current["fields"]["preferred_building"]
        counts["returning_users"] += 1
        if current["candidates"][0]["building"] == building:
            counts["first_choice_matches"] += 1
        else:
            revised = send(client, user, "new-session", "优先" + building + "楼", current["version"])
            assert revised["candidates"][0]["building"] == building and not revised["bookings"]
            counts["restatements"] += 1
    if enabled:
        user = "fixture-user-N"
        ambiguous = send(client, user, "guard-session", "12月7日9点，2人自习半小时")
        assert ambiguous["questions"] and not ambiguous["action"] and not ambiguous["bookings"]
        explicit = send(client, user, "conflict-session", REQUEST + "，必须C楼")
        assert {c["building"] for c in explicit["candidates"]} == {"C"}
        cleared = send(client, user, "conflict-session", "/清除偏好", explicit["version"])
        assert cleared["preferences"] == {} and cleared["action"] == explicit["action"]
        assert not cleared["bookings"] and send(client, user, "guard-session", "/查看偏好", ambiguous["version"])["preferences"] == {}
        assert send(client, "fixture-user-O", "guard-session", "/查看偏好")["preferences"] == {"preferred_building": "O"}
    return counts


def verify(route, rule_mode, memory):
    from fastapi.testclient import TestClient
    if route == "sdk":
        from app.hybrid_api import app
    else:
        from app.main import app
    with TestClient(app) as client:
        if rule_mode != "off":
            assert "preferences" not in send(client, "fixture-user", "rule-session", "/查看偏好")
            result = measure_rules(client, rule_mode)
        else:
            assert "clauses" not in send(client, "fixture-user", "rule-session", "/规则 确认")
            result = measure_memory(client, memory)
        print(json.dumps({"route": route, "rules": rule_mode, "memory": memory, **result}), flush=True)


def run():
    with tempfile.TemporaryDirectory(prefix="campus-experiments-") as folder:
        for route, project in PROJECTS.items():
            path = ROOT / project
            exe = path / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            for rule_mode, memory in [("off", False), ("off", True), ("keyword", False), ("tfidf", False)]:
                db = Path(folder) / f"{route}-{rule_mode}-{memory}.sqlite"
                env = {**os.environ, "CAMPUS_DB": str(db), "AGENT_DB_PATH": str(db),
                       "CAMPUS_NOW": "2026-12-07T07:45:00+08:00", "CAMPUS_HYBRID_LLM": "0",
                       "AGENT_ENABLE_LLM": "0", "CAMPUS_RULE_RETRIEVAL": rule_mode,
                       "CAMPUS_PREFERENCE_MEMORY": str(int(memory)), "PYTHONUTF8": "1"}
                subprocess.run([exe, ROOT / "database/campus_dataset.py", "--db", db], env=env,
                               check=True, capture_output=True)
                subprocess.run([exe, Path(__file__).resolve(), route, rule_mode, str(int(memory))],
                               cwd=path, env=env, check=True)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        run()
    else:
        sys.path.insert(0, os.getcwd())
        verify(sys.argv[1], sys.argv[2], sys.argv[3] == "1")
