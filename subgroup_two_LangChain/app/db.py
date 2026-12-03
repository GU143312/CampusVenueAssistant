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


class BookingConflictError(RuntimeError):
    pass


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

    def latest_open_run(self, session_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM task_runs
                WHERE session_id = ? AND status IN ('collecting', 'awaiting_confirmation', 'recovering')
                ORDER BY updated_at DESC LIMIT 1
                """,
                (session_id,),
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
    ) -> tuple[dict[str, Any], bool]:
        booking_id = f"BK-{uuid.uuid4().hex[:8].upper()}"
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT * FROM bookings WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing:
                    connection.commit()
                    return dict(existing), True
                room = connection.execute(
                    "SELECT room_id FROM rooms WHERE room_id = ? AND enabled = 1 AND requires_lab = 0",
                    (room_id,),
                ).fetchone()
                if room is None:
                    raise ValueError("研讨室不存在或不可用")
                conflict = connection.execute(
                    """
                    SELECT booking_id FROM bookings
                    WHERE room_id = ? AND status = 'CONFIRMED'
                      AND start_at < ? AND end_at > ?
                    LIMIT 1
                    """,
                    (room_id, end_at, start_at),
                ).fetchone()
                if conflict:
                    raise BookingConflictError("该时段刚刚被其他用户预约")
                connection.execute(
                    """
                    INSERT INTO bookings(
                        booking_id, user_id, room_id, start_at, end_at,
                        status, idempotency_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'CONFIRMED', ?, ?)
                    """,
                    (
                        booking_id,
                        user_id,
                        room_id,
                        start_at,
                        end_at,
                        idempotency_key,
                        now_local().isoformat(),
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        booking = self.get_booking(booking_id)
        if booking is None:
            raise RuntimeError("预约写入后无法回读")
        return booking, False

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

    def cancel_booking(self, booking_id: str, user_id: str) -> dict[str, Any]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM bookings WHERE booking_id = ?",
                    (booking_id,),
                ).fetchone()
                if row is None:
                    raise ValueError("预约编号不存在")
                if row["user_id"] != user_id:
                    raise AuthorizationError("不能取消其他用户的预约")
                connection.execute(
                    "UPDATE bookings SET status = 'CANCELLED' WHERE booking_id = ?",
                    (booking_id,),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return self.get_booking(booking_id) or {"booking_id": booking_id, "status": "CANCELLED"}

