from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import campus_dataset


CHINA_TZ = timezone(timedelta(hours=8))


def now_local() -> datetime:
    return datetime.now(CHINA_TZ).replace(tzinfo=None, microsecond=0)


BookingConflictError = campus_dataset.BookingConflictError


class AuthorizationError(RuntimeError):
    pass


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        try:
            yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        dataset = campus_dataset.initialize(self.path)
        self.base_date = datetime.fromisoformat(dataset["base_date"]).date()
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def query_rooms(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rooms = campus_dataset.read_rooms(connection)
        return [room for room in rooms if room["enabled"] and not room["requires_lab"]]

    @staticmethod
    def display_room(room: dict[str, Any]) -> dict[str, Any]:
        rules = campus_dataset.POLICY["rules"]
        display = dict(room)
        display["features"] = [campus_dataset.EQUIPMENT_LABELS[code] for code in display.pop("equipment")]
        display.update(building=room["building"] + "座", active=int(room["enabled"]),
                       open_hour=rules["open_hour"], close_hour=rules["close_hour"])
        return display

    def list_rooms(self) -> list[dict[str, Any]]:
        return [self.display_room(room) for room in self.query_rooms()]

    def room_schedule(self, room_id: str, date_local: str):
        from room_schedule import room_schedule
        with self.connect() as con:
            con.execute("BEGIN")
            code, data = room_schedule(con, room_id, date_local, campus_dataset.scenario_now())
        if code != "OK":
            raise ValueError(code)
        return data

    def get_room(self, room_id: str) -> dict[str, Any] | None:
        room_id = room_id.upper()
        room = next((item for item in self.query_rooms() if item["room_id"] == room_id), None)
        return self.display_room(room) if room else None

    def room_timetable(self, room_id: str, booking_date: str) -> list[dict[str, Any]]:
        start = f"{booking_date}T00:00:00"
        end = f"{booking_date}T23:59:59"
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT room_id, start_at, end_at, kind, seats, 'timetable' AS source
                FROM timetable
                WHERE room_id = ? AND start_at < ? AND end_at > ?
                UNION ALL
                SELECT room_id, start_at, end_at, purpose AS kind, seats, 'booking' AS source
                FROM bookings
                WHERE room_id = ? AND status = 'CONFIRMED' AND start_at < ? AND end_at > ?
                ORDER BY start_at
                """,
                (room_id.upper(), end, start, room_id.upper(), end, start),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_policies(self) -> list[dict[str, Any]]:
        return [{"policy_id": item["clause_id"], "title": item["title"],
                 "body": item["text"], "severity": "hard"} for item in campus_dataset.POLICY["clauses"]]

    def overlapping_bookings(self, start_at: str, end_at: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM bookings
                WHERE status = 'CONFIRMED' AND start_at < ? AND end_at > ?
                """,
                (end_at, start_at),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_user_bookings(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT b.*, r.room_name, r.building || '座' AS building
                FROM bookings b JOIN rooms r ON r.room_id = b.room_id
                WHERE b.user_id = ? AND b.status = 'CONFIRMED'
                ORDER BY b.start_at
                """,
                (user_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_preference(self, user_id: str) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM user_preferences WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            return {"user_id": user_id, "preferred_building": None, "feature_weights": {}}
        result = dict(row)
        result["feature_weights"] = json.loads(result.pop("feature_weights_json"))
        return result

    def save_preference(self, user_id: str, building: str | None) -> dict[str, Any]:
        timestamp = now_local().isoformat()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO user_preferences(user_id, preferred_building, feature_weights_json, updated_at)
                VALUES (?, ?, '{}', ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    preferred_building = excluded.preferred_building,
                    updated_at = excluded.updated_at
                """,
                (user_id, building, timestamp),
            )
        return self.get_preference(user_id)

    def save_message(self, session_id: str, user_id: str, role: str, content: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO messages(session_id, user_id, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, user_id, role, content, now_local().isoformat()),
            )

    def create_run(self, session_id: str, user_id: str, intent: str, goal: dict[str, Any], status: str) -> str:
        run_id = f"RUN-{uuid.uuid4().hex[:10].upper()}"
        timestamp = now_local().isoformat()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO task_runs(run_id, session_id, user_id, intent, goal_json, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, session_id, user_id, intent, json.dumps(goal, ensure_ascii=False), status, timestamp, timestamp),
            )
        return run_id

    def update_run(
        self,
        run_id: str,
        *,
        goal: dict[str, Any] | None = None,
        status: str | None = None,
        recovery_count: int | None = None,
    ) -> None:
        fields = ["updated_at = ?"]
        values: list[Any] = [now_local().isoformat()]
        if goal is not None:
            fields.append("goal_json = ?")
            values.append(json.dumps(goal, ensure_ascii=False))
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if recovery_count is not None:
            fields.append("recovery_count = ?")
            values.append(recovery_count)
        values.append(run_id)
        with self.connect() as connection:
            connection.execute(f"UPDATE task_runs SET {', '.join(fields)} WHERE run_id = ?", values)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM task_runs WHERE run_id = ?", (run_id,)).fetchone()
        result = self._row(row)
        if result:
            result["goal"] = json.loads(result.pop("goal_json"))
        return result

    def latest_open_run(
        self,
        session_id: str,
        user_id: str,
        intents: tuple[str, ...] = ("search", "book"),
    ) -> dict[str, Any] | None:
        placeholders = ", ".join("?" for _ in intents)
        with self.connect() as connection:
            row = connection.execute(
                f"""
                SELECT * FROM task_runs
                WHERE session_id = ? AND user_id = ? AND intent IN ({placeholders}) AND status IN ('collecting', 'awaiting_confirmation', 'recovering')
                ORDER BY updated_at DESC LIMIT 1
                """,
                (session_id, user_id, *intents),
            ).fetchone()
        result = self._row(row)
        if result:
            result["goal"] = json.loads(result.pop("goal_json"))
        return result

    def create_pending_action(
        self,
        run_id: str,
        session_id: str,
        user_id: str,
        action_type: str,
        payload: dict[str, Any],
        ttl_minutes: int,
    ) -> dict[str, Any]:
        self.supersede_pending_actions(run_id)
        action_id = f"ACT-{uuid.uuid4().hex[:10].upper()}"
        created_at = now_local()
        expires_at = created_at + timedelta(minutes=ttl_minutes)
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO pending_actions(
                    action_id, run_id, session_id, user_id, action_type,
                    payload_json, status, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING', ?, ?)
                """,
                (
                    action_id,
                    run_id,
                    session_id,
                    user_id,
                    action_type,
                    json.dumps(payload, ensure_ascii=False),
                    expires_at.isoformat(),
                    created_at.isoformat(),
                ),
            )
        return self.get_pending_action(action_id) or {}

    def get_pending_action(self, action_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM pending_actions WHERE action_id = ?", (action_id,)).fetchone()
        result = self._row(row)
        if result:
            result["payload"] = json.loads(result.pop("payload_json"))
        return result

    def update_pending_action(self, action_id: str, *, payload: dict[str, Any] | None = None, status: str | None = None) -> None:
        fields: list[str] = []
        values: list[Any] = []
        if payload is not None:
            fields.append("payload_json = ?")
            values.append(json.dumps(payload, ensure_ascii=False))
        if status is not None:
            fields.append("status = ?")
            values.append(status)
            if status == "CONFIRMED":
                fields.append("confirmed_at = ?")
                values.append(now_local().isoformat())
        if not fields:
            return
        values.append(action_id)
        with self.connect() as connection:
            connection.execute(f"UPDATE pending_actions SET {', '.join(fields)} WHERE action_id = ?", values)

    def supersede_session_actions(self, session_id: str, user_id: str) -> None:
        with self.connect() as connection:
            connection.execute("UPDATE pending_actions SET status='SUPERSEDED' WHERE session_id=? AND user_id=? AND status='PENDING'",
                               (session_id, user_id))

    def supersede_pending_actions(self, run_id: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE pending_actions SET status = 'SUPERSEDED' WHERE run_id = ? AND status = 'PENDING'",
                (run_id,),
            )

    def log_tool_event(
        self,
        run_id: str,
        tool_name: str,
        phase: str,
        status: str,
        tool_input: dict[str, Any],
        tool_output: Any,
        latency_ms: int,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO tool_events(
                    run_id, tool_name, phase, status, input_json, output_json, latency_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    tool_name,
                    phase,
                    status,
                    json.dumps(tool_input, ensure_ascii=False, default=str),
                    json.dumps(tool_output, ensure_ascii=False, default=str),
                    latency_ms,
                    now_local().isoformat(),
                ),
            )

    def list_tool_events(self, run_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM tool_events WHERE run_id = ? ORDER BY event_id",
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_booking(
        self,
        *,
        user_id: str,
        room_id: str,
        start_at: str,
        end_at: str,
        idempotency_key: str,
        purpose: str = "discussion", seats: int = 1, legs: list | None = None, equipment=(),
        socket_type: str | None = None, socket_min_count: int | None = None,
    ) -> tuple[dict[str, Any], bool]:
        legs = legs or [dict(room_id=room_id,start_at=start_at,end_at=end_at)]
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                action = connection.execute("SELECT * FROM pending_actions WHERE action_id=?", (idempotency_key,)).fetchone()
                if action:
                    if action["user_id"] != user_id or action["action_type"] != "CREATE_BOOKING":
                        raise AuthorizationError("预约操作不属于当前用户")
                    if action["status"] not in ("PENDING", "CONFIRMED"):
                        raise ValueError("旧确认操作已失效")
                    if action["status"] == "PENDING" and datetime.fromisoformat(action["expires_at"]) <= now_local():
                        raise ValueError("确认操作已过期")
                    payload = json.loads(action["payload_json"])
                    if not any(c["legs"] == legs for c in payload.get("candidates", [])):
                        raise ValueError("所选方案已更新，需要再次确认")
                rows, replay = campus_dataset.reserve(
                    self.path,
                    user_id,
                    legs,
                    purpose,
                    seats,
                    idempotency_key,
                    campus_dataset.scenario_now(),
                    equipment=equipment,
                    connection=connection,
                    socket_type=socket_type,
                    socket_min_count=socket_min_count,
                )
                if action:
                    payload["booking_result"] = rows[0]
                    payload["selected_legs"] = legs
                    connection.execute("UPDATE pending_actions SET status='CONFIRMED',payload_json=?,confirmed_at=? WHERE action_id=?",
                                       (json.dumps(payload), now_local().isoformat(), idempotency_key))
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_booking(rows[0]["booking_id"]), replay

    def get_booking(self, booking_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT b.*, r.room_name, r.building || '座' AS building
                FROM bookings b JOIN rooms r ON r.room_id = b.room_id
                WHERE b.booking_id = ?
                """,
                (booking_id,),
            ).fetchone()
        return self._row(row)

    def cancel_booking(self, booking_id: str, user_id: str, action_id: str | None = None) -> dict[str, Any]:
        from booking_rules import cancel_plan
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if action_id:
                    action = connection.execute("SELECT * FROM pending_actions WHERE action_id=?", (action_id,)).fetchone()
                    if not action or action["user_id"] != user_id or action["action_type"] != "CANCEL_BOOKING":
                        raise AuthorizationError("取消操作不属于当前用户")
                    if action["status"] not in ("PENDING", "CONFIRMED"):
                        raise ValueError("旧取消操作已失效")
                    if action["status"] == "PENDING" and datetime.fromisoformat(action["expires_at"]) <= now_local():
                        raise ValueError("取消操作已过期")
                    if json.loads(action["payload_json"])["booking_id"] != booking_id:
                        raise ValueError("取消目标不一致")
                cancel_plan(connection, booking_id, user_id)
                if action_id:
                    connection.execute("UPDATE pending_actions SET status='CONFIRMED',confirmed_at=? WHERE action_id=?",
                                       (now_local().isoformat(), action_id))
                connection.commit()
            except PermissionError as exc:
                connection.rollback()
                raise AuthorizationError(str(exc)) from exc
            except Exception:
                connection.rollback()
                raise
        return self.get_booking(booking_id)
