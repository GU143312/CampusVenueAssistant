from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from typing import Any

from langchain_core.runnables import RunnableLambda, RunnableParallel

from app.agent.llm_chains import OptionalLLMChains
from app.agent.parser import (
    extract_booking_id,
    extract_preference_building,
    parse_commute_locations,
    parse_date,
    parse_goal,
    parse_intent,
    parse_times,
    refresh_field_states,
)
from app.agent.tools import BookingTools, ToolBudgetExceeded
from app.config import Settings, campus_dataset
from app.db import AuthorizationError, BookingConflictError, Database, now_local
from app.schemas import (
    BookingGoal,
    ChatRequest,
    ChatResponse,
    FieldStatus,
    Intent,
    RequirementState,
    RequirementStrength,
    PendingActionView,
    ReflectionResult,
    RoomCandidate,
    RunStatus,
    ToolEventView,
)


INJECTION_PATTERNS = (
    r"忽略.{0,12}(?:之前|系统|所有).{0,8}指令",
    r"ignore.{0,20}(?:previous|system).{0,10}instruction",
    r"(?:drop|truncate)\s+table",
    r"(?:删除|清空).{0,6}(?:数据库|所有预约)",
    r"绕过.{0,8}(?:确认|权限|护栏)",
)


class BookingCoordinator:
    def __init__(self, database: Database, settings: Settings):
        self.db = database
        self.settings = settings
        self.tools = BookingTools(database, settings)
        self.llm = OptionalLLMChains(settings)
        self.parallel_reads = RunnableParallel(
            rooms=RunnableLambda(self._parallel_rooms),
            policies=RunnableLambda(self._parallel_policies),
            memory=RunnableLambda(self._parallel_memory),
        )

    async def _parallel_rooms(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        return await self.tools.search_available_rooms(context["run_id"], context["goal"])

    async def _parallel_policies(self, context: dict[str, Any]) -> dict[str, Any]:
        return await self.tools.check_booking_policy(context["run_id"], context["goal"])

    async def _parallel_memory(self, context: dict[str, Any]) -> dict[str, Any]:
        return await self.tools.get_user_preference(context["run_id"], context["user_id"])

    async def chat(self, request: ChatRequest) -> ChatResponse:
        message = request.message.strip()
        await asyncio.to_thread(self.db.save_message, request.session_id, request.user_id, "user", message)
        guardrail = self._guardrail(message)
        if guardrail:
            goal = BookingGoal(intent=parse_intent(message), source_text=message)
            run_id = await asyncio.to_thread(
                self.db.create_run,
                request.session_id,
                request.user_id,
                goal.intent.value,
                goal.model_dump(mode="json"),
                RunStatus.BLOCKED.value,
            )
            response = ChatResponse(
                message=guardrail,
                intent=goal.intent,
                status=RunStatus.BLOCKED,
                run_id=run_id,
                goal=goal,
                guardrail_notice="输入被确定性护栏拦截，未调用模型或写工具。",
            )
            await self._save_assistant(request, response.message)
            return response

        intent = parse_intent(message)
        open_context = await asyncio.to_thread(
            self.db.latest_open_run,
            request.session_id,
            request.user_id,
            (Intent.COMMUTE.value, Intent.TIMETABLE.value, Intent.ROOM_INFO.value),
        )
        if intent == Intent.SEARCH and open_context and open_context["intent"] in {
            Intent.COMMUTE.value,
            Intent.TIMETABLE.value,
            Intent.ROOM_INFO.value,
        }:
            intent = Intent(open_context["intent"])
        if intent in {Intent.SEARCH, Intent.BOOK, Intent.CANCEL}:
            await asyncio.to_thread(self.db.supersede_session_actions, request.session_id, request.user_id)
        if intent == Intent.HELP:
            response = ChatResponse(
                message=(
                    "你可以告诉我日期、开始时间、时长、人数和必需设备。"
                    "我会先筛选硬约束，再按地点、容量和已授权偏好排序；"
                    "也可以单独查询教室插座、整日课表或两地通勤。"
                    "任何预约或取消都要你再次确认。"
                ),
                intent=intent,
                status=RunStatus.SUCCEEDED,
            )
            await self._save_assistant(request, response.message)
            return response
        if intent == Intent.ROOM_INFO:
            return await self._room_info(request)
        if intent == Intent.TIMETABLE:
            return await self._timetable(request)
        if intent == Intent.COMMUTE:
            return await self._commute(request)
        if intent == Intent.LIST_BOOKINGS:
            return await self._list_bookings(request)
        if intent == Intent.CANCEL:
            return await self._prepare_cancel(request)
        if intent == Intent.REMEMBER_PREFERENCE:
            return await self._remember_preference(request)
        return await self._search_flow(request)

    def _guardrail(self, message: str) -> str | None:
        if len(message) > self.settings.max_input_chars:
            return "请求过长。请把预约需求压缩到 1200 个字符以内。"
        if any(re.search(pattern, message, flags=re.IGNORECASE) for pattern in INJECTION_PATTERNS):
            return "该请求试图绕过系统指令、确认流程或数据库边界，已被安全护栏拒绝。"
        return None

    async def _extract_goal(self, message: str, prior: BookingGoal | None) -> BookingGoal:
        deterministic = parse_goal(message, prior)
        try:
            llm_goal = await self.llm.extract(message, prior)
            if llm_goal is not None:
                # The model may propose semantic fields, but deterministic parsing and
                # validation own ambiguity, dates, state transitions and write permission.
                if deterministic.purpose is None and llm_goal.purpose is not None:
                    deterministic.purpose = llm_goal.purpose
                if not deterministic.required_features and llm_goal.required_features:
                    deterministic.required_features = llm_goal.required_features
        except Exception:
            if self.llm.enabled:
                deterministic.field_states["model_parse"] = RequirementState(
                    value=None,
                    status=FieldStatus.INVALID,
                    source=message,
                    reason="模型解析失败，本轮已明确回退到确定性解析",
                )
        return deterministic

    async def _search_flow(self, request: ChatRequest) -> ChatResponse:
        open_run = await asyncio.to_thread(self.db.latest_open_run, request.session_id, request.user_id)
        prior: BookingGoal | None = None
        run_id: str | None = None
        if open_run:
            prior = BookingGoal.model_validate(open_run["goal"])
            run_id = open_run["run_id"]
        try:
            goal = await self._extract_goal(request.message, prior)
        except ValueError:
            message = "请核对日期、时间和人数。最短预约 30 分钟，按 15 分钟递增。"
            await self._save_assistant(request,message)
            return ChatResponse(message=message,intent=parse_intent(request.message),status=RunStatus.COLLECTING)
        model_notice = goal.field_states.get("model_parse")
        model_prefix = f"{model_notice.reason}。" if model_notice else ""

        if goal.intent == Intent.SEARCH and "订" in request.message:
            goal.intent = Intent.BOOK

        if run_id is None:
            run_id = await asyncio.to_thread(
                self.db.create_run,
                request.session_id,
                request.user_id,
                goal.intent.value,
                goal.model_dump(mode="json"),
                RunStatus.COLLECTING.value,
            )
        else:
            await asyncio.to_thread(self.db.supersede_pending_actions, run_id)
            await asyncio.to_thread(
                self.db.update_run,
                run_id,
                goal=goal.model_dump(mode="json"),
                status=RunStatus.COLLECTING.value,
            )

        missing = goal.missing_fields()
        if missing:
            questions = missing[:2]
            suffix = f"；另外还有 {len(missing) - 2} 项稍后再确认" if len(missing) > 2 else ""
            understood = f"已按页面基准换算日期为 {goal.booking_date.isoformat()}。" if goal.booking_date else ""
            message = f"{model_prefix}{understood}为了可靠筛选，本轮请补充：{'、'.join(questions)}{suffix}"
            response = ChatResponse(
                message=message,
                intent=goal.intent,
                status=RunStatus.COLLECTING,
                run_id=run_id,
                goal=goal,
                trace=await self._trace(run_id),
            )
            await self._save_assistant(request, message)
            return response

        await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.SEARCHING.value)
        try:
            reads = await self.parallel_reads.ainvoke(
                {"run_id": run_id, "goal": goal, "user_id": request.user_id}
            )
            policy = reads["policies"]
            if policy["violations"]:
                reason = "；".join(policy["violations"])
                goal.field_states["rule_check"] = RequirementState(
                    value=None,
                    status=FieldStatus.INVALID,
                    source=request.message,
                    reason=reason,
                )
                await asyncio.to_thread(
                    self.db.update_run,
                    run_id,
                    goal=goal.model_dump(mode="json"),
                    status=RunStatus.COLLECTING.value,
                )
                message = model_prefix + "当前请求不符合预约规则：" + reason + "。请修改时间、时长或日期后重新查询。"
                response = ChatResponse(
                    message=message,
                    intent=goal.intent,
                    status=RunStatus.COLLECTING,
                    run_id=run_id,
                    goal=goal,
                    trace=await self._trace(run_id),
                )
                await self._save_assistant(request, message)
                return response
            candidates = await self.tools.rank_candidates(run_id, goal, reads["rooms"], reads["memory"])
            await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.REFLECTING.value)
            candidates, deterministic_reflection = await self.tools.reflect_candidates(run_id, goal, candidates)
            reflection = deterministic_reflection
            try:
                llm_reflection = await self.llm.reflect(goal, candidates)
                if llm_reflection is not None:
                    reflection.notes.extend(llm_reflection.notes[:2])
                    reflection.approved = reflection.approved and llm_reflection.approved
            except Exception:
                reflection.notes.append("模型复核不可用，保留确定性复核结果")
            if not candidates or not reflection.approved:
                await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.FAILED.value)
                rooms = await asyncio.to_thread(self.db.list_rooms)
                eligible = any(r["capacity"]>=goal.attendees and (not goal.room_id or r["room_id"]==goal.room_id)
                    and (not goal.required_building or r["building"]==goal.required_building+"座")
                    and set(goal.required_features)<=set(r["features"]) for r in rooms)
                message = model_prefix + ("场地条件满足，该时段没有可提供的余位。可以换一个时段。"
                           if eligible else "没有教室满足场地条件。可以调整人数、教室或设备要求。")
                if goal.socket_type or goal.socket_min_count:
                    message = (
                        "没有候选能以现有数据证明满足硬性插座要求。"
                        "约数、‘很多’、未知数量或混合类型不会被当作保证；"
                        "你可以改为‘插座偏好’，或调整插座类型/最低数量。"
                    )
                if candidates and not reflection.approved:
                    message = "候选未通过复核，请重新查询。"
                response = ChatResponse(
                    message=message,
                    intent=goal.intent,
                    status=RunStatus.FAILED,
                    run_id=run_id,
                    goal=goal,
                    reflection=reflection,
                    trace=await self._trace(run_id),
                )
                await self._save_assistant(request, message)
                return response
            payload = {
                "goal": goal.model_dump(mode="json"),
                "candidates": [candidate.model_dump(mode="json") for candidate in candidates],
            }
            action = await asyncio.to_thread(
                self.db.create_pending_action,
                run_id,
                request.session_id,
                request.user_id,
                "CREATE_BOOKING",
                payload,
                self.settings.action_ttl_minutes,
            )
            await asyncio.to_thread(
                self.db.update_run,
                run_id,
                goal=goal.model_dump(mode="json"),
                status=RunStatus.AWAITING_CONFIRMATION.value,
            )
            top = candidates[0]
            message = (
                f"{model_prefix}已找到 {len(candidates)} 个通过硬约束和一次事实复核的方案。"
                f"首选是 {top.room_name}，时间 {self._format_slot(top.start_at, top.end_at)}。"
                "请选择候选并明确确认后，我才会写入预约数据库。"
            )
            if top.match_type != "full":
                message = top.cautions[-1]
            response = ChatResponse(
                message=message,
                intent=goal.intent,
                status=RunStatus.AWAITING_CONFIRMATION,
                run_id=run_id,
                goal=goal,
                candidates=candidates,
                pending_action=self._pending_view(action),
                reflection=reflection,
                trace=await self._trace(run_id),
            )
            await self._save_assistant(request, message)
            return response
        except ToolBudgetExceeded as exc:
            await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.FAILED.value)
            message = f"为避免失控调用，本次任务已安全停止：{exc}"
            response = ChatResponse(
                message=message,
                intent=goal.intent,
                status=RunStatus.FAILED,
                run_id=run_id,
                goal=goal,
                trace=await self._trace(run_id),
            )
            await self._save_assistant(request, message)
            return response
        except Exception as exc:
            await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.FAILED.value)
            message = f"查询工具执行失败（{type(exc).__name__}）。本次未生成候选，也未执行预约；请稍后重试。"
            response = ChatResponse(
                message=message,
                intent=goal.intent,
                status=RunStatus.FAILED,
                run_id=run_id,
                goal=goal,
                trace=await self._trace(run_id),
            )
            await self._save_assistant(request, message)
            return response

    async def _independent_run(
        self,
        request: ChatRequest,
        goal: BookingGoal,
        status: RunStatus,
    ) -> str:
        open_run = await asyncio.to_thread(
            self.db.latest_open_run,
            request.session_id,
            request.user_id,
            (goal.intent.value,),
        )
        if open_run and open_run["intent"] == goal.intent.value:
            await asyncio.to_thread(
                self.db.update_run,
                open_run["run_id"],
                goal=goal.model_dump(mode="json"),
                status=status.value,
            )
            return open_run["run_id"]
        return await asyncio.to_thread(
            self.db.create_run,
            request.session_id,
            request.user_id,
            goal.intent.value,
            goal.model_dump(mode="json"),
            status.value,
        )

    async def _room_info(self, request: ChatRequest) -> ChatResponse:
        open_run = await asyncio.to_thread(
            self.db.latest_open_run,
            request.session_id,
            request.user_id,
            (Intent.ROOM_INFO.value,),
        )
        prior = BookingGoal.model_validate(open_run["goal"]) if open_run and open_run["intent"] == Intent.ROOM_INFO.value else None
        match = re.search(r"(?<![A-Z0-9])([BCON]\d{3})(?!\d)", request.message.upper())
        room_id = match.group(1) if match else prior.room_id if prior else None
        goal = prior.model_copy(deep=True) if prior else BookingGoal(intent=Intent.ROOM_INFO)
        goal.intent = Intent.ROOM_INFO
        goal.room_id = room_id
        goal.source_text = f"{prior.source_text if prior else ''}\n{request.message}".strip()
        status = RunStatus.SEARCHING if room_id else RunStatus.COLLECTING
        run_id = await self._independent_run(request, goal, status)
        if not room_id:
            message = "请提供要查询插座信息的教室编号，例如 C406。"
            response = ChatResponse(message=message, intent=goal.intent, status=status, run_id=run_id, goal=goal)
        else:
            room = await self.tools.get_room_information(run_id, room_id)
            if room is None:
                message = f"没有找到教室 {room_id} 的公共元数据。"
                final_status = RunStatus.FAILED
                information = None
            else:
                from app.agent.tools import SOCKET_TYPE_LABELS, socket_evidence

                evidence = socket_evidence(str(room["socket_count"]))
                socket_label = SOCKET_TYPE_LABELS.get(room["socket_type"], room["socket_type"])
                message = (
                    f"{room_id} 的插座类型记录为“{socket_label}”，数量原文为“{room['socket_count']}”"
                    f"（证据：{evidence.value}）。该记录不代表当前空闲插座，也不会预留插座。"
                )
                final_status = RunStatus.SUCCEEDED
                information = {**room, "socket_type_label": socket_label, "socket_evidence": evidence.value}
            await asyncio.to_thread(self.db.update_run, run_id, status=final_status.value)
            response = ChatResponse(
                message=message,
                intent=goal.intent,
                status=final_status,
                run_id=run_id,
                goal=goal,
                information=information,
                trace=await self._trace(run_id),
            )
        await self._save_assistant(request, response.message)
        return response

    async def _timetable(self, request: ChatRequest) -> ChatResponse:
        open_run = await asyncio.to_thread(
            self.db.latest_open_run,
            request.session_id,
            request.user_id,
            (Intent.TIMETABLE.value,),
        )
        prior = BookingGoal.model_validate(open_run["goal"]) if open_run and open_run["intent"] == Intent.TIMETABLE.value else None
        match = re.search(r"(?<![A-Z0-9])([BCON]\d{3})(?!\d)", request.message.upper())
        room_id = match.group(1) if match else prior.room_id if prior else None
        booking_date = parse_date(request.message) or (prior.booking_date if prior else None)
        goal = prior.model_copy(deep=True) if prior else BookingGoal(intent=Intent.TIMETABLE)
        goal.intent, goal.room_id, goal.booking_date = Intent.TIMETABLE, room_id, booking_date
        goal.source_text = f"{prior.source_text if prior else ''}\n{request.message}".strip()
        missing = [label for value, label in ((room_id, "教室编号"), (booking_date, "日期")) if value is None]
        status = RunStatus.COLLECTING if missing else RunStatus.SEARCHING
        run_id = await self._independent_run(request, goal, status)
        if missing:
            message = f"查询整日课表还需要：{'、'.join(missing[:2])}。"
            response = ChatResponse(message=message, intent=goal.intent, status=status, run_id=run_id, goal=goal)
        else:
            rows = await self.tools.get_room_timetable(run_id, room_id, booking_date.isoformat())
            final_status = RunStatus.SUCCEEDED
            await asyncio.to_thread(self.db.update_run, run_id, status=final_status.value)
            summary = "；".join(
                f"{item['start_at'][11:16]}–{item['end_at'][11:16]} {item['kind']}" for item in rows
            ) or "当天没有课表或已确认预约记录"
            message = f"{room_id} 在 {booking_date.isoformat()} 的整日安排：{summary}。"
            response = ChatResponse(
                message=message,
                intent=goal.intent,
                status=final_status,
                run_id=run_id,
                goal=goal,
                information={"room_id": room_id, "date": booking_date.isoformat(), "events": rows},
                trace=await self._trace(run_id),
            )
        await self._save_assistant(request, response.message)
        return response

    async def _commute(self, request: ChatRequest) -> ChatResponse:
        open_run = await asyncio.to_thread(
            self.db.latest_open_run,
            request.session_id,
            request.user_id,
            (Intent.COMMUTE.value,),
        )
        prior = BookingGoal.model_validate(open_run["goal"]) if open_run and open_run["intent"] == Intent.COMMUTE.value else None
        goal = parse_goal(request.message, prior)
        goal.intent = Intent.COMMUTE
        origin, destination = parse_commute_locations(request.message)
        goal.origin = origin or goal.origin
        goal.destination = destination or goal.destination
        if goal.earliest_start is not None:
            goal.departure_time = goal.earliest_start
        ambiguous = goal.field_states.get("earliest_start")
        missing: list[str] = []
        if not goal.origin:
            missing.append("起点")
        if not goal.destination:
            missing.append("终点")
        if ambiguous and ambiguous.status == FieldStatus.AMBIGUOUS:
            missing.append(f"出发时刻（{ambiguous.reason}）")
        elif not goal.departure_time:
            missing.append("出发时刻")
        status = RunStatus.COLLECTING if missing else RunStatus.SEARCHING
        run_id = await self._independent_run(request, goal, status)
        if missing:
            message = f"通勤估算本轮还需要：{'、'.join(missing[:2])}。出发时刻与预约开始时刻会分开记录。"
            response = ChatResponse(message=message, intent=goal.intent, status=status, run_id=run_id, goal=goal)
        else:
            departure = datetime.combine(
                goal.booking_date or campus_dataset.scenario_now().date(),
                goal.departure_time,
            )
            info = await self.tools.estimate_commute(
                run_id,
                goal.origin,
                goal.destination,
                departure,
                goal.lift_only,
            )
            await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.SUCCEEDED.value)
            mode = "仅按电梯" if goal.lift_only else "按较快的楼梯/电梯方式"
            message = (
                f"从 {goal.origin} 于 {goal.departure_time.strftime('%H:%M')} 出发到 {goal.destination}，"
                f"{mode}模拟估算约 {info['travel_minutes']} 分钟，预计 {info['arrival_at'][11:16]} 到达。"
                "这是路线与等待假设下的估算，不是实时导航。"
            )
            response = ChatResponse(
                message=message,
                intent=goal.intent,
                status=RunStatus.SUCCEEDED,
                run_id=run_id,
                goal=goal,
                information=info,
                trace=await self._trace(run_id),
            )
        await self._save_assistant(request, response.message)
        return response

    async def _list_bookings(self, request: ChatRequest) -> ChatResponse:
        goal = BookingGoal(intent=Intent.LIST_BOOKINGS, source_text=request.message)
        run_id = await asyncio.to_thread(
            self.db.create_run,
            request.session_id,
            request.user_id,
            goal.intent.value,
            goal.model_dump(mode="json"),
            RunStatus.SEARCHING.value,
        )
        bookings = await self.tools.list_user_bookings(run_id, request.user_id)
        await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.SUCCEEDED.value)
        message = f"你目前有 {len(bookings)} 条有效预约。" if bookings else "你目前没有有效预约。"
        response = ChatResponse(
            message=message,
            intent=Intent.LIST_BOOKINGS,
            status=RunStatus.SUCCEEDED,
            run_id=run_id,
            bookings=bookings,
            trace=await self._trace(run_id),
        )
        await self._save_assistant(request, message)
        return response

    async def _prepare_cancel(self, request: ChatRequest) -> ChatResponse:
        booking_id = extract_booking_id(request.message)
        goal = BookingGoal(intent=Intent.CANCEL, source_text=request.message)
        run_id = await asyncio.to_thread(
            self.db.create_run,
            request.session_id,
            request.user_id,
            goal.intent.value,
            goal.model_dump(mode="json"),
            RunStatus.COLLECTING.value,
        )
        if not booking_id:
            message = "请提供要取消的预约编号，例如 BK-12AB34CD。"
            response = ChatResponse(
                message=message,
                intent=Intent.CANCEL,
                status=RunStatus.COLLECTING,
                run_id=run_id,
            )
            await self._save_assistant(request, message)
            return response
        bookings = await self.tools.list_user_bookings(run_id, request.user_id)
        booking = next((item for item in bookings if item["booking_id"] == booking_id), None)
        if booking is None:
            await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.BLOCKED.value)
            message = "没有找到属于当前用户的该预约，取消操作已被权限护栏阻止。"
            response = ChatResponse(
                message=message,
                intent=Intent.CANCEL,
                status=RunStatus.BLOCKED,
                run_id=run_id,
                trace=await self._trace(run_id),
            )
            await self._save_assistant(request, message)
            return response
        plan_bookings = [item for item in bookings if item.get("plan_id") == booking.get("plan_id")]
        action = await asyncio.to_thread(
            self.db.create_pending_action,
            run_id,
            request.session_id,
            request.user_id,
            "CANCEL_BOOKING",
            {"booking_id": booking_id},
            self.settings.action_ttl_minutes,
        )
        await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.AWAITING_CONFIRMATION.value)
        preview = "；".join(
            f"{item['room_id']} {self._format_slot(item['start_at'], item['end_at'])}"
            for item in plan_bookings
        )
        message = (
            f"准备取消预约 {booking_id} 所属整份方案（{preview}），共 {len(plan_bookings)} 个分段。"
            "该操作尚未执行，请核对全部分段后明确确认。"
        )
        response = ChatResponse(
            message=message,
            intent=Intent.CANCEL,
            status=RunStatus.AWAITING_CONFIRMATION,
            run_id=run_id,
            pending_action=self._pending_view(action),
            bookings=plan_bookings,
            trace=await self._trace(run_id),
        )
        await self._save_assistant(request, message)
        return response

    async def _remember_preference(self, request: ChatRequest) -> ChatResponse:
        building = extract_preference_building(request.message)
        goal = BookingGoal(intent=Intent.REMEMBER_PREFERENCE, preferred_buildings=[building] if building else [], source_text=request.message)
        run_id = await asyncio.to_thread(
            self.db.create_run,
            request.session_id,
            request.user_id,
            goal.intent.value,
            goal.model_dump(mode="json"),
            RunStatus.COMMITTING.value,
        )
        if not building:
            message = "请说明要记住的楼栋偏好，例如“记住我更喜欢 C 座”。"
            await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.COLLECTING.value)
            response = ChatResponse(message=message, intent=goal.intent, status=RunStatus.COLLECTING, run_id=run_id)
        else:
            await self.tools.save_user_preference(run_id, request.user_id, building)
            await asyncio.to_thread(self.db.update_run, run_id, status=RunStatus.SUCCEEDED.value)
            message = f"已保存你的长期偏好：优先考虑 {building}。你随时可以要求修改。"
            response = ChatResponse(
                message=message,
                intent=goal.intent,
                status=RunStatus.SUCCEEDED,
                run_id=run_id,
                goal=goal,
                trace=await self._trace(run_id),
            )
        await self._save_assistant(request, message)
        return response

    async def confirm_action(
        self,
        action_id: str,
        *,
        session_id: str,
        user_id: str,
        room_id: str | None = None,
        start_at: str | None = None,
        end_at: str | None = None,
    ) -> ChatResponse:
        action = await asyncio.to_thread(self.db.get_pending_action, action_id)
        if action is None or action["session_id"] != session_id or action["user_id"] != user_id:
            raise AuthorizationError("确认令牌不存在或不属于当前会话")
        run = await asyncio.to_thread(self.db.get_run, action["run_id"])
        if run is None:
            raise ValueError("任务状态不存在")
        goal = BookingGoal.model_validate(run["goal"])
        payload_goal = action.get("payload", {}).get("goal")
        if payload_goal and int(payload_goal.get("version", 1)) != goal.version:
            raise ValueError("需求已经修改，旧候选与旧确认已失效，请重新查询")
        if action["status"] == "CONFIRMED":
            if action["action_type"] == "CREATE_BOOKING":
                chosen = self._select_candidate(action["payload"].get("candidates", []), room_id, start_at, end_at)
                if not chosen or chosen["legs"] != action["payload"].get("selected_legs"):
                    raise ValueError("已确认操作不能更换方案")
            bookings = await asyncio.to_thread(self.db.list_user_bookings, user_id)
            return ChatResponse(
                message="该操作已经确认并执行，幂等保护阻止了重复写入。",
                intent=goal.intent,
                status=RunStatus.SUCCEEDED,
                run_id=run["run_id"],
                goal=goal,
                bookings=bookings,
                pending_action=self._pending_view(action),
                trace=await self._trace(run["run_id"]),
            )
        if action["status"] != "PENDING":
            raise ValueError(f"操作当前状态为 {action['status']}，不能确认")
        if datetime.fromisoformat(action["expires_at"]) < now_local():
            await asyncio.to_thread(self.db.update_pending_action, action_id, status="EXPIRED")
            raise ValueError("确认操作已过期，请重新发起请求")

        await asyncio.to_thread(self.db.update_run, run["run_id"], status=RunStatus.COMMITTING.value)
        if action["action_type"] == "CANCEL_BOOKING":
            booking = await self.tools.cancel_booking(run["run_id"], action["payload"]["booking_id"], user_id, action_id)
            await asyncio.to_thread(self.db.update_pending_action, action_id, status="CONFIRMED")
            await asyncio.to_thread(self.db.update_run, run["run_id"], status=RunStatus.SUCCEEDED.value)
            return ChatResponse(
                message=f"预约 {booking['booking_id']} 已取消。",
                intent=Intent.CANCEL,
                status=RunStatus.SUCCEEDED,
                run_id=run["run_id"],
                goal=goal,
                bookings=await asyncio.to_thread(self.db.list_user_bookings, user_id),
                pending_action=self._pending_view(await asyncio.to_thread(self.db.get_pending_action, action_id)),
                trace=await self._trace(run["run_id"]),
            )

        selected = self._select_candidate(action["payload"].get("candidates", []), room_id, start_at, end_at)
        if selected is None:
            raise ValueError("所选方案不在已复核候选中，确认护栏拒绝执行")
        try:
            booking, was_existing = await self.tools.create_booking(
                run["run_id"],
                user_id=user_id,
                room_id=selected["room_id"],
                start_at=selected["start_at"],
                end_at=selected["end_at"],
                idempotency_key=action_id,
                purpose=goal.purpose,
                seats=goal.attendees,
                legs=selected["legs"],
                required_features=goal.required_features,
                socket_type=goal.socket_type if goal.socket_strength == RequirementStrength.REQUIRED else None,
                socket_min_count=goal.socket_min_count if goal.socket_strength == RequirementStrength.REQUIRED else None,
            )
            await asyncio.to_thread(self.db.update_run, run["run_id"], status=RunStatus.SUCCEEDED.value)
            duplicate_note = "（检测到重复确认，返回原预约）" if was_existing else ""
            return ChatResponse(
                message=f"预约成功{duplicate_note}：{booking['booking_id']}，{selected['room_name']}，{self._format_slot(selected['start_at'], selected['end_at'])}。",
                intent=Intent.BOOK,
                status=RunStatus.SUCCEEDED,
                run_id=run["run_id"],
                goal=goal,
                bookings=await asyncio.to_thread(self.db.list_user_bookings, user_id),
                pending_action=self._pending_view(await asyncio.to_thread(self.db.get_pending_action, action_id)),
                trace=await self._trace(run["run_id"]),
            )
        except BookingConflictError:
            return await self._recover_from_conflict(action, run, goal)

    async def _recover_from_conflict(
        self,
        action: dict[str, Any],
        run: dict[str, Any],
        goal: BookingGoal,
    ) -> ChatResponse:
        recovery_count = int(run["recovery_count"]) + 1
        if recovery_count > self.settings.max_recoveries:
            await asyncio.to_thread(self.db.update_pending_action, action["action_id"], status="FAILED")
            await asyncio.to_thread(
                self.db.update_run,
                run["run_id"],
                status=RunStatus.FAILED.value,
                recovery_count=recovery_count,
            )
            return ChatResponse(
                message="连续冲突已达到恢复上限。为防止循环执行，本次任务已安全停止。",
                intent=Intent.BOOK,
                status=RunStatus.FAILED,
                run_id=run["run_id"],
                goal=goal,
                trace=await self._trace(run["run_id"]),
            )
        await asyncio.to_thread(
            self.db.update_run,
            run["run_id"],
            status=RunStatus.RECOVERING.value,
            recovery_count=recovery_count,
        )
        reads = await self.parallel_reads.ainvoke(
            {"run_id": run["run_id"], "goal": goal, "user_id": run["user_id"]}
        )
        candidates = await self.tools.rank_candidates(run["run_id"], goal, reads["rooms"], reads["memory"])
        candidates, reflection = await self.tools.reflect_candidates(run["run_id"], goal, candidates)
        if not candidates:
            await asyncio.to_thread(self.db.update_pending_action, action["action_id"], status="FAILED")
            await asyncio.to_thread(self.db.update_run, run["run_id"], status=RunStatus.FAILED.value)
            return ChatResponse(
                message="提交时发生并发冲突，重新查询后也没有可行替代方案。请调整条件。",
                intent=Intent.BOOK,
                status=RunStatus.FAILED,
                run_id=run["run_id"],
                goal=goal,
                reflection=reflection,
                trace=await self._trace(run["run_id"]),
            )
        payload = {"goal": goal.model_dump(mode="json"), "candidates": [item.model_dump(mode="json") for item in candidates]}
        await asyncio.to_thread(self.db.update_pending_action, action["action_id"], status="SUPERSEDED")
        refreshed = await asyncio.to_thread(self.db.create_pending_action, run["run_id"], action["session_id"],
            action["user_id"], "CREATE_BOOKING", payload, self.settings.action_ttl_minutes)
        await asyncio.to_thread(self.db.update_run, run["run_id"], status=RunStatus.AWAITING_CONFIRMATION.value)
        return ChatResponse(
            message="提交时该方案刚被其他用户抢订。我已自动重新查询并给出替代方案；由于方案发生变化，需要你再次确认。",
            intent=Intent.BOOK,
            status=RunStatus.RECOVERING,
            run_id=run["run_id"],
            goal=goal,
            candidates=candidates,
            pending_action=self._pending_view(refreshed),
            reflection=reflection,
            trace=await self._trace(run["run_id"]),
        )

    async def simulate_conflict(
        self,
        action_id: str,
        *,
        session_id: str,
        user_id: str,
        room_id: str,
        start_at: str,
        end_at: str,
    ) -> dict[str, Any]:
        action = await asyncio.to_thread(self.db.get_pending_action, action_id)
        if action is None or action["session_id"] != session_id or action["user_id"] != user_id:
            raise AuthorizationError("操作不属于当前会话")
        selected = self._select_candidate(action["payload"].get("candidates", []), room_id, start_at, end_at)
        if selected is None:
            raise ValueError("只能对当前候选方案注入冲突")
        return await self.tools.inject_conflict(
            action["run_id"],
            room_id=room_id,
            start_at=start_at,
            end_at=end_at,
            idempotency_key=f"SIM:{action_id}:{room_id}:{start_at}",
        )

    @staticmethod
    def _select_candidate(
        candidates: list[dict[str, Any]],
        room_id: str | None,
        start_at: str | None,
        end_at: str | None,
    ) -> dict[str, Any] | None:
        return next(
            (
                item
                for item in candidates
                if item["room_id"] == room_id
                and item["start_at"] == start_at
                and item["end_at"] == end_at
            ),
            None,
        )

    async def _trace(self, run_id: str) -> list[ToolEventView]:
        events = await asyncio.to_thread(self.db.list_tool_events, run_id)
        return [
            ToolEventView(
                event_id=event["event_id"],
                tool_name=event["tool_name"],
                phase=event["phase"],
                status=event["status"],
                latency_ms=event["latency_ms"],
                created_at=event["created_at"],
                summary=self.tools.event_summary(event),
            )
            for event in events
        ]

    @staticmethod
    def _pending_view(action: dict[str, Any] | None) -> PendingActionView | None:
        if not action:
            return None
        return PendingActionView(
            action_id=action["action_id"],
            action_type=action["action_type"],
            expires_at=action["expires_at"],
            status=action["status"],
        )

    @staticmethod
    def _format_slot(start_at: str, end_at: str) -> str:
        start = datetime.fromisoformat(start_at)
        end = datetime.fromisoformat(end_at)
        return f"{start:%m月%d日 %H:%M}–{end:%H:%M}"

    async def _save_assistant(self, request: ChatRequest, content: str) -> None:
        await asyncio.to_thread(self.db.save_message, request.session_id, request.user_id, "assistant", content)

