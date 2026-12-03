"""Persistent form actions. Only the trusted UI MCP connection exposes confirmation."""

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager, closing

from domain.query_service import QueryService, envelope
from storage.repository import campus_dataset, database_path, connect_readonly
from booking_rules import BookingConflictError, cancel_plan


class BookingService:
    def __init__(self, path=None, clock=time.time):
        self.path = path or database_path()
        self.clock = clock

    @contextmanager
    def transaction(self):
        con = sqlite3.connect(self.path.resolve().as_uri() + "?mode=rw", uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            with con:
                con.execute("PRAGMA foreign_keys=ON")
                con.execute("BEGIN IMMEDIATE")
                con.execute("""CREATE TABLE IF NOT EXISTS sdk_actions (
                    action_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, user_id TEXT NOT NULL,
                    kind TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
                    expires REAL NOT NULL, result TEXT)""")
                con.execute("""CREATE TABLE IF NOT EXISTS sdk_revisions (
                    session_id TEXT NOT NULL, user_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    PRIMARY KEY(session_id,user_id))""")
                yield con
        finally:
            con.close()

    @staticmethod
    def revision(con, session_id, user_id):
        row = con.execute("SELECT revision FROM sdk_revisions WHERE session_id=? AND user_id=?",
                          (session_id, user_id)).fetchone()
        return row[0] if row else 0

    def advance(self, con, session_id, user_id):
        con.execute("""INSERT INTO sdk_revisions VALUES(?,?,1) ON CONFLICT(session_id,user_id)
                    DO UPDATE SET revision=revision+1""", (session_id, user_id))
        con.execute("UPDATE sdk_actions SET status='SUPERSEDED' WHERE session_id=? AND user_id=? AND status='PENDING'",
                    (session_id, user_id))
        return self.revision(con, session_id, user_id)

    def _action(self, con, session_id, user_id, kind, payload):
        if not session_id or not user_id:
            raise ValueError("缺少演示用户或会话")
        con.execute("UPDATE sdk_actions SET status='SUPERSEDED' WHERE session_id=? AND user_id=? AND status='PENDING'",
                    (session_id, user_id))
        revision = self.revision(con, session_id, user_id)
        payload = {**payload, "revision": revision}
        action_id = uuid.uuid4().hex
        expires = self.clock() + 20 * 60
        con.execute("INSERT INTO sdk_actions VALUES(?,?,?,?,?,'PENDING',?,NULL)",
                    (action_id, session_id, user_id, kind, json.dumps(payload), expires))
        return dict(action_id=action_id, action_type=kind, status="PENDING", expires_at=expires, revision=revision)

    def invalidate(self, session_id, user_id):
        with self.transaction() as con:
            revision = self.advance(con, session_id, user_id)
        return envelope({"invalidated": True, "revision": revision})

    def prepare_booking(self, request, session_id, user_id, revision=None):
        # Take the revision before the potentially slow search. Never publish an
        # older completion over a newer edit, even for empty results or recovery.
        if revision is None:
            revision = self.invalidate(session_id, user_id)["data"]["revision"]
        result = QueryService(self.path).search(request)
        with self.transaction() as con:
            if self.revision(con, session_id, user_id) != revision or revision < 1:
                return envelope(code="STALE_REQUIREMENTS", message="需求已更新，本次查询结果已丢弃。")
            if result["ok"] and result["data"]["candidates"]:
                result["data"]["pending_action"] = self._action(
                    con, session_id, user_id, "CREATE_BOOKING", result["data"])
        return result

    def list_bookings(self, user_id):
        with closing(connect_readonly(self.path)) as con:
            rows = [dict(r) for r in con.execute(
                "SELECT * FROM bookings WHERE user_id=? AND status='CONFIRMED' ORDER BY start_at,booking_id", (user_id,))]
        return envelope({"bookings": rows})

    def prepare_cancel(self, booking_id, session_id, user_id):
        with self.transaction() as con:
            self.advance(con, session_id, user_id)
            row = con.execute("SELECT * FROM bookings WHERE booking_id=? AND user_id=? AND status='CONFIRMED'",
                              (booking_id, user_id)).fetchone()
            if row is None:
                return envelope(code="FORBIDDEN", message="没有找到属于当前用户的有效预约")
            rows = [dict(r) for r in con.execute(
                "SELECT * FROM bookings WHERE plan_id=? AND user_id=? ORDER BY start_at", (row["plan_id"], user_id))]
            action = self._action(con, session_id, user_id, "CANCEL_BOOKING", {"booking_id": booking_id})
        return envelope({"pending_action": action, "bookings": rows,
                         "notice": "将取消此方案全部分段；尚未执行，请核对后确认。"})

    def confirm(self, action_id, session_id, user_id, candidate_id=None):
        recover_request = None
        with self.transaction() as con:
            action = con.execute("SELECT * FROM sdk_actions WHERE action_id=? AND session_id=? AND user_id=?",
                                 (action_id, session_id, user_id)).fetchone()
            if action is None:
                return envelope(code="FORBIDDEN", message="操作不属于当前用户和会话")
            if action["status"] == "CONFIRMED":
                result = json.loads(action["result"])
                if result.get("candidate_id") != candidate_id:
                    return envelope(code="INVALID_ACTION", message="已确认操作不能更换方案")
                # Return current rows, including cancellation, never resurrect an old booking.
                ids = [r["booking_id"] for r in result["bookings"]]
                result["bookings"] = [dict(con.execute("SELECT * FROM bookings WHERE booking_id=?", (bid,)).fetchone()) for bid in ids]
                return envelope({**result, "replayed": True})
            if action["status"] != "PENDING":
                return envelope(code="INVALID_ACTION", message="旧操作已失效，请重新查询或申请取消")
            if action["expires"] <= self.clock():
                con.execute("UPDATE sdk_actions SET status='EXPIRED' WHERE action_id=?", (action_id,))
                return envelope(code="EXPIRED", message="确认已过期，请重新发起")
            payload = json.loads(action["payload"])
            revision = payload.get("revision")
            if revision != self.revision(con, session_id, user_id):
                return envelope(code="INVALID_ACTION", message="旧需求不能执行，请重新查询。")
            if action["kind"] == "CANCEL_BOOKING":
                if candidate_id is not None:
                    return envelope(code="INVALID_ACTION", message="取消操作不接受预约候选")
                try:
                    rows = cancel_plan(con, payload["booking_id"], user_id)
                except PermissionError as exc:
                    return envelope(code="FORBIDDEN", message=str(exc))
            else:
                candidate = next((c for c in payload["candidates"] if c["candidate_id"] == candidate_id), None)
                if candidate is None:
                    return envelope(code="INVALID_ACTION", message="所选方案不属于待确认候选")
                req = payload["searched_scope"]
                # Savepoint rolls back earlier legs if a later leg conflicts.
                con.execute("SAVEPOINT reserve_plan")
                try:
                    rows, _ = campus_dataset.reserve(self.path, user_id, candidate["legs"], req["purpose"],
                        req["participants"], action_id, campus_dataset.scenario_now(),
                        equipment=req["required_equipment"], connection=con)
                except (BookingConflictError, ValueError):
                    con.execute("ROLLBACK TO reserve_plan")
                    con.execute("UPDATE sdk_actions SET status='CONFLICT' WHERE action_id=?", (action_id,))
                    recover_request = req
                finally:
                    con.execute("RELEASE reserve_plan")
            if recover_request is None:
                result = {"bookings": rows, "replayed": False, "candidate_id": candidate_id,
                          "action_type": action["kind"]}
                con.execute("UPDATE sdk_actions SET status='CONFIRMED',result=? WHERE action_id=?",
                            (json.dumps(result), action_id))
                return envelope(result)
        recovery = self.prepare_booking(recover_request, session_id, user_id, revision)
        return {**envelope(code="CONFLICT", message="原方案已变化，已重新查询；替代方案需要再次确认。"),
                "data": {"recovery": recovery}}
