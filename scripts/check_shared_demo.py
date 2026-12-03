"""Explicit network smoke check of the saved public demo. No model/API calls."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
from gradio_client import Client

from scripts.share_demo import read_access
from storage.repository import ROOT


def main():
    access = read_access()
    url = access["url"].rstrip("/")
    database = ROOT / "data/demo.sqlite"
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    checks = []
    with httpx.Client(base_url=url, timeout=45, follow_redirects=True) as http:
        response = http.get("/")
        assert response.status_code == 200 and 'auth_required' in response.text
        checks.append("Public HTTPS login page reachable")
        assert http.get("/config").status_code in (401, 403)
        assert http.get("/gradio_api/info").status_code in (401, 403)
        checks.append("Unauthenticated config and API blocked")
        assert http.post("/login", data={"username": access["username"], "password": "deliberately-wrong"}).status_code in (400, 401, 403)
        checks.append("Incorrect password rejected")
        assert http.post("/login", data={"username": access["username"], "password": access["password"]}).status_code == 200
        assert http.get("/config").status_code == 200
        for filename in (ROOT / "README.md", database):
            response = http.get("/gradio_api/file=" + quote(str(filename.resolve()), safe=""))
            assert response.status_code in (403, 404), (filename.name, response.status_code)
        checks.append("Authenticated file requests cannot read repository/database")
    auth = (access["username"], access["password"])
    client = Client(url, auth=auth, verbose=False, httpx_kwargs={"timeout": 45})
    common = ["2026-10-23", "15:30", "19:30", 120, 6, ["projector"], "Any building", "C"]
    result = client.predict(*common, api_name="/query_rooms")
    assert result[2]["ok"] and result[2]["data"]["total_matches"] == 16
    assert result[1]["data"][0][0] == "C301"
    checks.append("Default query: 16 slots, C301 first")
    required = common.copy()
    required[2], required[6] = "17:30", "C"
    result = client.predict(*required, api_name="/query_rooms")
    assert result[2]["ok"] and result[2]["data"]["total_matches"] == 0 and not result[1]["data"]
    checks.append("Required C: no match, no automatic relaxation")
    flexible = required.copy()
    flexible[6] = "Any building"
    result = client.predict(*flexible, api_name="/query_rooms")
    assert {row[0] for row in result[1]["data"]} == {"B201", "B203", "B204"}
    checks.append("User allows alternatives: B201, B203, B204")
    policy = client.predict("duration", api_name="/query_policy")
    assert policy["ok"] and any(c["clause_id"] == "P001" for c in policy["data"]["clauses"])
    checks.append("Policy retrieval returns P001")
    clients = [client] + [Client(url, auth=auth, verbose=False, httpx_kwargs={"timeout": 45}) for _ in range(2)]
    def concurrent_query(item):
        other, args = item
        return other.predict(*args, api_name="/query_rooms")[2]["data"]["total_matches"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        counts = list(pool.map(concurrent_query, zip(clients, (common, required, flexible))))
    assert counts == [16, 0, 3], counts
    checks.append("Three simultaneous clients return separate expected results")
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before
    checks.append("Demo database hash unchanged")
    report = {"public_url": url, "checked_at": datetime.now(timezone.utc).isoformat(), "passed": checks,
        "limit": "Public URL tested from this host. Classroom and cellular networks still need a device check."}
    (ROOT / "work/shared-validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
