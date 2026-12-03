import hashlib
import sqlite3
import uuid
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from domain.schemas import SearchRequest
from storage.repository import campus_dataset, connect_readonly

from availability import search as shared_search

TZ = ZoneInfo("Asia/Macau")
POLICY = campus_dataset.POLICY


def now_local():
    return campus_dataset.scenario_now()


def envelope(data=None, code="OK", message=None):
    return {"schema_version": "campus-booking/v1", "ok": code == "OK", "code": code,
            "data": data, "error": {"message": message} if message else None,
            "meta": {"rule_version": POLICY["version"], "call_id": str(uuid.uuid4()), "simulated": True}}


class QueryService:
    def __init__(self, db_path: Path | None = None, now=None):
        self.db_path = db_path
        self.now = now or now_local()

    def search(self, payload):
        try:
            req = SearchRequest.model_validate(payload)
        except ValidationError as exc:
            return envelope(code="INVALID_ARGUMENT", message="; ".join(
                f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()))
        first = datetime.combine(req.date_local, req.earliest_start)
        last = datetime.combine(req.date_local, req.latest_end)
        from contextlib import closing
        try:
            with closing(connect_readonly(self.db_path)) as con:
                con.execute("BEGIN")
                metadata = dict(con.execute("SELECT key,value FROM metadata"))
                if metadata["rule_version"] != POLICY["version"]:
                    return envelope(code="RULE_MISMATCH", message="Fixture and policy versions differ")
                candidates, excluded = shared_search(con, first=first,last=last,minutes=req.duration_minutes,
                    people=req.participants,purpose=req.purpose,now=self.now.replace(tzinfo=None),
                    equipment=req.required_equipment,building=req.required_building,room_id=req.room_id,origin=req.origin,lift_only=req.lift_only,flexible=req.flexible_time)
        except ValueError as exc:
            return envelope(code="INVALID_ARGUMENT",message=str(exc))
        except (sqlite3.Error, KeyError):
            return envelope(code="DATA_UNAVAILABLE",message="Demo database is missing or invalid")
        for c in candidates:
            start,end = (datetime.fromisoformat(c[k]).replace(tzinfo=TZ) for k in ("start_at","end_at"))
            signature = [(l["room_id"],l["start_at"],l["end_at"]) for l in c["legs"]]
            digest = hashlib.sha256(str((signature,req.purpose,req.participants)).encode()).hexdigest()[:16]
            c.update(candidate_id=f"cand_{digest}", start_ts=int(start.timestamp()),end_ts=int(end.timestamp()),
                start_local=start.isoformat(),end_local=end.isoformat(),
                preferred_building_match=c["building"]==req.preferred_building,
                rule_ids=[p["clause_id"] for p in POLICY["clauses"]])
        candidates.sort(key=lambda c:(-c["usable_minutes"],not c["preferred_building_match"],c["start_ts"],c["room_id"]))
        return envelope({"candidates": candidates[:req.limit], "total_matches": len(candidates),
            "truncated": len(candidates) > req.limit, "searched_scope": req.model_dump(mode="json"),
            "excluded_rooms_by_first_reason": dict(excluded), "queried_at": self.now.isoformat(),
            "dataset": metadata["dataset"], "notice": "模拟数据；查询不锁定场地，不会创建预约。"})

    def policies(self, query: str, top_k=3):
        if not isinstance(query, str) or not query.strip() or len(query) > 500 or type(top_k) is not int or not 1 <= top_k <= 5:
            return envelope(code="INVALID_ARGUMENT", message="Provide a query (1-500 characters) and top_k (1-5)")
        q = query.casefold()
        # Transparent lexical baseline, not embedding search or a confidence probability.
        hits = []
        for clause in POLICY["clauses"]:
            score = sum(word in q for word in clause["keywords"])
            if score:
                hits.append({k: v for k, v in clause.items() if k != "keywords"} | {"score": score, "version": POLICY["version"]})
        hits.sort(key=lambda p: (-p["score"], p["clause_id"]))
        return envelope({"clauses": hits[:top_k], "retrieval": "keyword_baseline", "matched": bool(hits)})

    def schedule(self, room_id, date_local):
        from contextlib import closing
        from room_schedule import room_schedule
        try:
            with closing(connect_readonly(self.db_path)) as con:
                con.execute("BEGIN")
                code, data = room_schedule(con, room_id, date_local, self.now)
            return envelope(data, code=code, message=None if code == "OK" else "房间、日期或数据版本不可用")
        except ValueError:
            return envelope(code="INVALID_ARGUMENT", message="Use a valid ISO date YYYY-MM-DD")
        except (sqlite3.Error, KeyError):
            return envelope(code="DATA_UNAVAILABLE", message="Demo database is missing or invalid")
