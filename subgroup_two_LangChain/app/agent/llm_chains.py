from __future__ import annotations

import os
from typing import Any

from langchain.chat_models import init_chat_model
from langchain_core.prompts import ChatPromptTemplate

from app.config import Settings
from app.schemas import BookingGoal, ReflectionResult, RoomCandidate


class OptionalLLMChains:
    """Optional structured LLM stages with deterministic fallbacks in the coordinator."""

    def __init__(self, settings: Settings):
        self.enabled = settings.enable_llm and bool(os.getenv("OPENAI_API_KEY"))
        self.extract_chain: Any = None
        self.reflect_chain: Any = None
        if not self.enabled:
            return
        model = init_chat_model(settings.model, temperature=0)
        extract_prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "你是校园研讨室预约需求提取器。只提取用户明确表达的信息；"
                    "硬约束不得擅自放宽，也不得用模型置信度替代用户表达。"
                    "无上下文的‘9点’不得选择上午或晚上；用途、可选设备、楼栋未提及时保持空值。"
                    "插座约数、‘很多’、未知或混合类型不得改写成精确保证。"
                    "你只能提出字段值，字段状态、规则校验、候选版本和写入权限由程序决定。"
                    "输出必须符合给定结构。",
                ),
                (
                    "human",
                    "当前已知目标：{prior_goal}\n用户新消息：{message}\n"
                    "只合并新消息明确修改的字段；未知字段保持为空，取消限制时清除对应值。",
                ),
            ]
        )
        reflect_prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "你是一次性事实复核器。只检查候选解释是否与结构化目标及工具数据一致；"
                    "不得创造房间、规则或空闲状态。",
                ),
                ("human", "目标：{goal}\n候选：{candidates}"),
            ]
        )
        self.extract_chain = extract_prompt | model.with_structured_output(BookingGoal)
        self.reflect_chain = reflect_prompt | model.with_structured_output(ReflectionResult)

    async def extract(self, message: str, prior: BookingGoal | None) -> BookingGoal | None:
        if not self.extract_chain:
            return None
        return await self.extract_chain.ainvoke(
            {"message": message, "prior_goal": prior.model_dump_json() if prior else "{}"}
        )

    async def reflect(self, goal: BookingGoal, candidates: list[RoomCandidate]) -> ReflectionResult | None:
        if not self.reflect_chain:
            return None
        return await self.reflect_chain.ainvoke(
            {
                "goal": goal.model_dump_json(),
                "candidates": "\n".join(item.model_dump_json() for item in candidates),
            }
        )

