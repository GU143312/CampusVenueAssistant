"""Private child process. Only allowlisted receipts cross the process boundary."""
import json
import hashlib
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import sys
import time

import cases
from protocol import NOW, ROOT
from episode_clock import freeze_action_clock, configure_stdio_clock
from transport import Meter, restrict_network


class Episode:
    def __init__(self, client, route, case, repeat, live, destination, permit):
        self.client = client
        self.route = route
        self.db = Path(os.environ["CAMPUS_DB"])
        self.destination = destination
        self.state = {"version": 0}
        self.identity = {"session_id": "fixture-session", "user_id": cases.OWNER}
        self.row = dict(case=case, repeat=repeat, route=route, complete=False, success=False,
                        checks=[], turns=[], errors=[])
        self.meter = Meter(live, self.save, permit)
        self.prompt_digests = []

    def save(self):
        tmp = self.destination.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.row, sort_keys=True), encoding="utf-8")
        tmp.replace(self.destination)

    def check(self, name, passed):
        self.row["checks"].append({"check": name, "passed": bool(passed)})

    def query(self, sql):
        with sqlite3.connect(self.db) as con:
            return con.execute(sql).fetchall()

    def effects(self, confirmed=0, cancelled=0):
        rows = dict(self.query("SELECT status,COUNT(*) FROM bookings GROUP BY status"))
        self.check("durable_booking_counts", rows == {k:v for k,v in (
            ("CONFIRMED", confirmed), ("CANCELLED", cancelled)) if v})
        self.row["checks"][-1].update(confirmed=rows.get("CONFIRMED",0), cancelled=rows.get("CANCELLED",0))

    def fields(self, **expected):
        fields = self.state.get("fields", {})
        self.check("requirement_fields", all(k in fields and fields[k] == v for k,v in expected.items()))

    def request(self, endpoint, data=None, *, eligible=False, status=200):
        from hybrid_model import extraction_prompt, EXTRACTION_INSTRUCTIONS
        t = dict(endpoint=endpoint, eligible=eligible, calls=0, attempts=0, upstream_status=None,
                 prompt_tokens=None, completion_tokens=None, total_tokens=None, transport_ms=None,
                 http_status=None, elapsed_ms=None, clarification=False, questions=0, errors=[])
        self.row["turns"].append(t)
        self.meter.turn = t
        if eligible:
            self.meter.expected = [
                {"role":"system", "content":EXTRACTION_INSTRUCTIONS},
                {"role":"user", "content":extraction_prompt(self.state, data["message"])},
            ]
        self.save()
        started = time.monotonic()
        try:
            url = "/api/hybrid/" + endpoint
            if data is None:
                response = self.client.get(url, params=self.identity)
            else:
                response = self.client.post(url, json={**self.identity, "version":self.state["version"], **data})
            t["http_status"] = response.status_code
            if response.status_code != status:
                t["errors"].append("app_http")
            if response.status_code == 200:
                self.state = response.json()
                self.check("route_and_clock", self.state["route"] == self.route and self.state["clock"] == NOW)
                if self.state.get("action"):
                    self.check("reset_expiry_clock", self.state["action"]["expires_at"] ==
                               datetime.fromisoformat(NOW).timestamp()+1200)
                if endpoint == "message":
                    t["questions"] = len(self.state.get("questions", []))
                    t["clarification"] = bool(t["questions"] or self.state.get("kind") == "clarify")
                if eligible and any("模型提取失败" in x.get("reason", "") for x in self.state["checklist"]):
                    t["errors"].append("extraction_failed")
            if t["attempts"] != int(eligible):
                t["errors"].append("call_count")
            return self.state
        finally:
            if eligible:
                checksum = (hashlib.sha256(json.dumps(self.meter.expected).encode()).hexdigest()
                            if t["attempts"] else None)
                self.prompt_digests.append(checksum)
                (self.db.parent/"pairing.json").write_text(json.dumps(self.prompt_digests))
            self.meter.turn = None
            t["elapsed_ms"] = round(1000 * (time.monotonic() - started))
            self.save()

    def chat(self, message, eligible=True):
        return self.request("message", {"message":message, "request_id":self.request_key()}, eligible=eligible)

    def request_key(self):
        return f"fixture-request-{len(self.row['turns'])}"

    def edit(self, field, value):
        return self.request("edit", {"field":field, "value":json.dumps(value), "request_id":self.request_key()})

    def offer(self):
        action = self.state.get("action") or {}
        choices = [c for c in self.state.get("candidates", []) if c.get("bookable")]
        if action.get("kind") == "cancel":
            return {"action_id":action["action_id"], "version":self.state["version"]}
        if action.get("kind") == "book" and choices:
            return {"action_id":action["action_id"], "version":self.state["version"],
                    "candidate_id":choices[0]["candidate_id"]}
        return None

    def confirm(self, offer, status=200):
        if offer is None:
            self.check("confirmation_available", False)
            return self.state
        return self.request("confirm", offer, status=status)

    def run(self):
        started = time.monotonic()
        self.save()
        try:
            with self.meter.observe():
                self.request("state")
                getattr(cases, self.row["case"])(self)
                last = self.state
                restored = self.request("state")
                self.check("restored_state", all(restored.get(key) == last.get(key) for key in
                           ("version","fields","action","bookings","kind")))
            self.row["complete"] = True
        except Exception:
            self.row["errors"].append("episode_exception")
        self.row["elapsed_ms"] = round(1000 * (time.monotonic() - started))
        self.row["success"] = (self.row["complete"] and all(c["passed"] for c in self.row["checks"])
                               and not any(t["errors"] for t in self.row["turns"]))
        self.save()


def main():
    route, case, repeat, mode, output = sys.argv[1:]
    permit = restrict_network(mode == "live")
    sys.path.insert(0, os.getcwd())
    sys.path.append(str(ROOT / "database"))
    from campus_dataset import initialize
    from fastapi.testclient import TestClient
    db = Path(os.environ["CAMPUS_DB"])
    initialize(db, require_new=True)
    cases.seed_case(db, case)
    freeze_action_clock()
    if route == "sdk":
        configure_stdio_clock()
        from app.hybrid_api import app
    else:
        from app.main import app
    with TestClient(app) as client:
        Episode(client, route, case, int(repeat), mode == "live", Path(output), permit).run()


if __name__ == "__main__":
    main()
