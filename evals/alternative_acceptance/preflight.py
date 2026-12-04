"""Check the case author's labels against an isolated fixture, without any agent."""
import argparse
import json
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from domain.query_service import QueryService
from scripts.seed import seed


def check(path):
    cases = json.loads(path.read_text(encoding="utf-8-sig"))
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "fixture.sqlite"
        seed(db, date(2026, 12, 3))
        service = QueryService(db, datetime.fromisoformat("2026-12-03T09:00:00+08:00"))

        def matches(req):
            result = service.search(req)
            if not result["ok"]:
                raise ValueError(result["code"])
            return result["data"]["total_matches"]

        for case in cases:
            req = case["original"]
            patch = case["witness_patch"]
            if matches(req) != 0:
                raise ValueError(f"{case['id']} original query has matches")
            if patch:
                if set(patch) - set(case["allowed_fields"]) or not matches(req | patch):
                    raise ValueError(f"{case['id']} invalid witness")
            elif case["action"] == "stop" and len(case["allowed_fields"]) == 3:
                if matches(req | dict(required_building=None, earliest_start="08:00", latest_end="22:00")):
                    raise ValueError(f"{case['id']} has a feasible alternative")
    print(f"{len(cases)} fixture labels checked (no agent runs)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="?", type=Path, default=Path(__file__).with_name("dev.json"))
    check(parser.parse_args().cases)
