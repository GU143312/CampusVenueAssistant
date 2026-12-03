from __future__ import annotations

import asyncio
import inspect
import json
import time as time_module
from datetime import datetime, time, timedelta
from typing import Any, Awaitable, Callable, TypeVar

from app.config import Settings, campus_dataset
from app.db import Database
from availability import search as shared_search
from app.schemas import BookingGoal, ReflectionResult, RoomCandidate


T = TypeVar("T")


class ToolBudgetExceeded(RuntimeError):
    pass


class BookingTools:
    """Whitelisted business tools. The coordinator never receives raw SQL access."""

    def __init__(self, database: Database, settings: Settings):
        self.db = database
        self.settings = settings

    async def _invoke(
        self,
        run_id: str,
        tool_name: str,
        phase: str,
        tool_input: dict[str, Any],
        operation: Callable[[], T] | Callable[[], Awaitable[T]],
    ) -> T:
        existing_calls = len(await asyncio.to_thread(self.db.list_tool_events, run_id))
        if existing_calls >= self.settings.max_tool_calls:
            raise ToolBudgetExceeded(f"工具调用已达到上限 {self.settings.max_tool_calls}")
        started = time_module.perf_counter()
        status = "ok"
        output: Any = None
        try:
            value = await asyncio.to_thread(operation)
            output = await value if inspect.isawaitable(value) else value
            return output
        except Exception as exc:
            status = "error"
            output = {"error": type(exc).__name__, "message": str(exc)}
            raise
        finally:
            latency_ms = int((time_module.perf_counter() - started) * 1000)
            await asyncio.to_thread(
                self.db.log_tool_event,
                run_id,
                tool_name,
                phase,
                status,
                tool_input,
                output,
                latency_ms,
            )

    async def search_available_rooms(self, run_id: str, goal: BookingGoal) -> list[dict[str, Any]]:
        async def operation() -> list[dict[str, Any]]:
            if goal.missing_fields() or self._policy_violations(goal):
                return []
            labels = campus_dataset.EQUIPMENT_LABELS
            if set(goal.required_features)-set(labels.values()):
                return []
            first = datetime.combine(goal.booking_date, goal.earliest_start)
            last = datetime.combine(goal.booking_date,goal.latest_end or time(22))
            def read():
                with self.db.connect() as con:
                    con.execute("BEGIN")
                    rows,_ = shared_search(con,first=first,last=last,minutes=goal.duration_minutes,people=goal.attendees,
                        purpose=goal.purpose,now=campus_dataset.scenario_now().replace(tzinfo=None),
                        equipment=[code for code,label in labels.items() if label in goal.required_features],
                        room_id=goal.room_id,building=goal.required_building,flexible=goal.flexible_time,origin=goal.origin,lift_only=goal.lift_only)
                return rows
            return await asyncio.to_thread(read)

        return await self._invoke(
            run_id,
            "search_available_rooms",
            "parallel-read",
            {"goal": goal.model_dump(mode="json")},
            operation,
        )

    def _policy_violations(self, goal: BookingGoal) -> list[str]:
        rules = campus_dataset.POLICY["rules"]
        violations = []
        duration = goal.duration_minutes
        step = rules["step_minutes"]
        if duration is not None and (not rules["min_duration"] <= duration <= rules["max_duration"] or duration % step):
            violations.append("单次使用时长为 30 分钟至当天开放时长，以 15 分钟为步长")
        for value in (goal.earliest_start, goal.latest_end):
            if value and (value.tzinfo is not None or value.minute % step or value.second or value.microsecond or
                          not time(rules["open_hour"]) <= value <= time(rules["close_hour"])):
                violations.append("时间须在 08:00–22:00 内并对齐 15 分钟")
                break
        if goal.latest_end and goal.earliest_start and goal.latest_end <= goal.earliest_start:
            violations.append("结束时间必须晚于开始时间")
        if goal.booking_date:
            today = campus_dataset.scenario_now().date()
            horizon = timedelta(days=rules["horizon_days"])
            if not today <= goal.booking_date < today + horizon:
                violations.append("仅支持从今天起连续 14 天的预约")
            elif not self.db.base_date <= goal.booking_date < self.db.base_date + horizon:
                violations.append("日期超出当前模拟数据集的覆盖范围")
        return violations

    async def check_booking_policy(self, run_id: str, goal: BookingGoal) -> dict[str, Any]:
        def operation() -> dict[str, Any]:
            return {"violations": self._policy_violations(goal), "policies": self.db.list_policies()}

        return await self._invoke(
            run_id,
            "check_booking_policy",
            "parallel-read",
            {"goal": goal.model_dump(mode="json")},
            operation,
        )

    async def get_user_preference(self, run_id: str, user_id: str) -> dict[str, Any]:
        return await self._invoke(
            run_id,
            "get_user_preference",
            "parallel-read",
            {"user_id": user_id},
            lambda: self.db.get_preference(user_id),
        )

    async def save_user_preference(self, run_id: str, user_id: str, building: str | None) -> dict[str, Any]:
        return await self._invoke(
            run_id,
            "save_user_preference",
            "memory-write",
            {"user_id": user_id, "building": building},
            lambda: self.db.save_preference(user_id, building),
        )

    async def rank_candidates(
        self,
        run_id: str,
        goal: BookingGoal,
        raw_candidates: list[dict[str, Any]],
        preference: dict[str, Any],
    ) -> list[RoomCandidate]:
        def operation() -> list[RoomCandidate]:
            ranked: list[RoomCandidate] = []
            seen_rooms: dict[str, int] = {}
            seen_plans = set()
            for candidate in raw_candidates:
                raw = self.db.display_room(candidate)
                key = (raw["room_id"],raw["start_at"],raw["end_at"])
                if key in seen_plans or seen_rooms.get(raw["room_id"], 0) >= 2:
                    continue
                seen_plans.add(key)
                score = 55.0
                reasons = ["满足人数、设备、开放时间和空闲状态等硬约束"]
                cautions: list[str] = []
                if goal.priority_note == "安静优先":
                    cautions.append("当前数据没有噪声字段，无法验证安静程度；请现场确认。")
                if raw["building"] in goal.preferred_buildings:
                    score += 18
                    reasons.append(f"符合地点偏好：{raw['building']}")
                elif goal.preferred_buildings:
                    cautions.append(f"不在首选地点 {', '.join(goal.preferred_buildings)}")
                if preference.get("preferred_building") == raw["building"]:
                    score += 7
                    reasons.append("符合已授权保存的长期偏好")
                unused = raw["capacity"] - (goal.attendees or 0)
                capacity_score = max(0, 12 - unused * 1.5)
                score += capacity_score
                reasons.append(f"容量 {raw['capacity']} 人，空间浪费较少")
                source = goal.source_text
                if "图书馆" in source or goal.priority_note == "距离优先":
                    if raw["building"] in ("N座","O座"):
                        score += 6
                        reasons.append("位于图书馆所在楼或对面楼栋")
                if goal.origin:
                    cautions.append(f"从 {goal.origin} 预计 {raw['travel_minutes']} 分钟")
                cautions.append(f"插座 {raw['socket_type']}，数量 {raw['socket_count']}")
                if raw["match_type"] != "full":
                    itinerary = " → ".join(f"{l['room_id']} {l['start_at'][11:16]}–{l['end_at'][11:16]}" for l in raw["legs"])
                    cautions.append(f"{itinerary}。实际用房 {raw['usable_minutes']} 分钟；请确认是否接受。")
                start_delay = (
                    datetime.fromisoformat(raw["start_at"])
                    - datetime.combine(goal.booking_date, goal.earliest_start)
                ).total_seconds() / 60
                score += max(0, 8 - start_delay / 30)
                if start_delay == 0:
                    reasons.append("可从首选时间开始")
                ranked.append(
                    RoomCandidate(
                        room_id=raw["room_id"],
                        room_name=raw["room_name"],
                        building=raw["building"],
                        capacity=raw["capacity"],
                        features=raw["features"],remaining_seats=raw["remaining_seats"],
                        legs=raw["legs"],match_type=raw["match_type"],usable_minutes=raw["usable_minutes"],
                        start_at=raw["start_at"],
                        end_at=raw["end_at"],
                        score=round(min(score, 100), 1),
                        reasons=reasons,
                        cautions=cautions,
                    )
                )
                seen_rooms[raw["room_id"]] = seen_rooms.get(raw["room_id"], 0) + 1
            ranked.sort(key=lambda item: (-item.usable_minutes,-item.score, item.start_at, item.capacity))
            return ranked[:6]

        return await self._invoke(
            run_id,
            "rank_candidates",
            "priority-ranking",
            {"candidate_count": len(raw_candidates), "goal": goal.model_dump(mode="json")},
            operation,
        )

    async def reflect_candidates(
        self,
        run_id: str,
        goal: BookingGoal,
        candidates: list[RoomCandidate],
    ) -> tuple[list[RoomCandidate], ReflectionResult]:
        def operation() -> tuple[list[RoomCandidate], ReflectionResult]:
            verified: list[RoomCandidate] = []
            notes: list[str] = []
            for candidate in candidates:
                start = datetime.fromisoformat(candidate.start_at)
                end = datetime.fromisoformat(candidate.end_at)
                valid = True
                if candidate.capacity < (goal.attendees or 0):
                    valid = False
                if not set(goal.required_features).issubset(set(candidate.features)):
                    valid = False
                if candidate.remaining_seats < goal.attendees or (candidate.match_type == "full" and candidate.usable_minutes != goal.duration_minutes):
                    valid = False
                if start.date() != goal.booking_date:
                    valid = False
                if valid:
                    verified.append(candidate)
                else:
                    notes.append(f"移除不满足事实检查的候选 {candidate.room_id}")
            result = ReflectionResult(
                approved=bool(verified),
                checked_count=len(candidates),
                removed_count=len(candidates) - len(verified),
                notes=notes or ["一次性复核通过：候选与工具事实一致"],
            )
            return verified, result

        return await self._invoke(
            run_id,
            "reflect_candidates_once",
            "bounded-reflection",
            {"candidate_count": len(candidates)},
            operation,
        )

    async def list_user_bookings(self, run_id: str, user_id: str) -> list[dict[str, Any]]:
        return await self._invoke(
            run_id,
            "list_user_bookings",
            "read",
            {"user_id": user_id},
            lambda: self.db.list_user_bookings(user_id),
        )

    async def create_booking(
        self,
        run_id: str,
        *,
        user_id: str,
        room_id: str,
        start_at: str,
        end_at: str,
        idempotency_key: str,
        purpose: str, seats: int, legs: list, required_features: list[str],
    ) -> tuple[dict[str, Any], bool]:
        return await self._invoke(
            run_id,
            "create_booking",
            "confirmed-write",
            {
                "user_id": user_id,
                "room_id": room_id,
                "start_at": start_at,
                "end_at": end_at,
                "idempotency_key": idempotency_key,
            },
            lambda: self.db.create_booking(
                user_id=user_id,
                room_id=room_id,
                start_at=start_at,
                end_at=end_at,
                idempotency_key=idempotency_key, purpose=purpose, seats=seats, legs=legs,
                equipment=[code for code,label in campus_dataset.EQUIPMENT_LABELS.items() if label in required_features],
            ),
        )

    async def cancel_booking(self, run_id: str, booking_id: str, user_id: str, action_id: str) -> dict[str, Any]:
        return await self._invoke(
            run_id,
            "cancel_booking",
            "confirmed-write",
            {"booking_id": booking_id, "user_id": user_id},
            lambda: self.db.cancel_booking(booking_id, user_id, action_id),
        )

    async def inject_conflict(
        self,
        run_id: str,
        *,
        room_id: str,
        start_at: str,
        end_at: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        booking, _ = await self._invoke(
            run_id,
            "simulate_competing_booking",
            "fault-injection",
            {"room_id": room_id, "start_at": start_at, "end_at": end_at},
            lambda: self.db.create_booking(
                user_id="conflict-bot",
                room_id=room_id,
                start_at=start_at,
                end_at=end_at,
                idempotency_key=idempotency_key,
            ),
        )
        return booking

    @staticmethod
    def event_summary(event: dict[str, Any]) -> str:
        try:
            output = json.loads(event.get("output_json", "{}"))
        except json.JSONDecodeError:
            return "工具已执行"
        if isinstance(output, list):
            return f"返回 {len(output)} 条结果"
        if isinstance(output, dict) and "error" in output:
            return output.get("message", "工具执行失败")
        return "执行完成"

