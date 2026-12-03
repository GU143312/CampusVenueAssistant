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
                    equipment=req.required_equipment,building=req.required_building,room_id=req.room_id,origin=req.origin,lift_only=req.lift_only)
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
        try:
            from datetime import date
            d = date.fromisoformat(date_local)
            if not self.now.date() <= d < self.now.date() + timedelta(days=POLICY["rules"]["horizon_days"]):
                return envelope(code="INVALID_ARGUMENT", message="Date outside two-week query horizon")
            con = connect_readonly(self.db_path)
            try:
                meta = dict(con.execute("SELECT key,value FROM metadata"))
                base = date.fromisoformat(meta["base_date"])
                if meta["rule_version"] != POLICY["version"]:
                    return envelope(code="RULE_MISMATCH", message="Fixture and policy versions differ")
                if not base <= d < base + timedelta(days=int(meta["horizon_days"])):
                    return envelope(code="DATA_OUT_OF_RANGE", message="Date outside seeded data")
                room = con.execute("SELECT room_id,enabled,requires_lab FROM rooms WHERE room_id=?", (room_id,)).fetchone()
                if room is None:
                    return envelope(code="NOT_FOUND", message="Unknown room")
                if not room["enabled"] or room["requires_lab"]:
                    return envelope(code="FORBIDDEN", message="Room unavailable to the ordinary demo user")
                midnight = datetime.combine(d, time.min)
                busy = campus_dataset.read_occupancy(con, midnight.isoformat(), (midnight + timedelta(days=1)).isoformat())
                return envelope({"room_id": room_id, "date_local": d.isoformat(), "opening": ["08:00", "22:00"],
                    "busy": [{"kind":r["kind"], "seats":r["seats"], "start_local": r["start_at"] + "+08:00", "end_local": r["end_at"] + "+08:00"}
                             for r in busy if r["room_id"] == room_id]})
            finally:
                con.close()
        except ValueError:
            return envelope(code="INVALID_ARGUMENT", message="Use a valid ISO date YYYY-MM-DD")
        except (sqlite3.Error, KeyError):
            return envelope(code="DATA_UNAVAILABLE", message="Demo database is missing or invalid")
