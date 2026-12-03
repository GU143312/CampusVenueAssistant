"""Extract explicit changes only. Neither interpreter has access to booking tools."""
import asyncio
import json
import re
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from domain.query_service import now_local


class Values(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date_local: str | None = None
    earliest_start: str | None = None
    latest_end: str | None = None
    duration_minutes: int | None = None
    participants: int | None = None
    required_equipment: list[str] | None = None
    required_building: str | None = None
    preferred_building: str | None = None
    purpose: Literal["study", "discussion"] | None = None
    room_id: str | None = None
    origin: str | None = None
    lift_only: bool | None = None
    flexible_time: bool | None = None


class Changes(BaseModel):
    values: Values = Field(default_factory=Values)
    changed_fields: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    resolved: list[str] = Field(default_factory=list)
    question: str = ""

    def patch(self):
        if not set(self.changed_fields) <= Values.model_fields.keys():
            raise ValueError("无法识别的字段")
        return {k: getattr(self.values, k) for k in self.changed_fields}


def offline(message, current):
    """Small Chinese classroom grammar. Unconsumed text always blocks search."""
    text = message.strip().upper()
    if text == "撤销未识别要求":
        return Changes(resolved=["request"])
    patch, blockers, questions = {}, [], []
    def take(pattern, fn):
        nonlocal text
        def consume(m):
            fn(m)
            return " "
        text = re.sub(pattern, consume, text)

    today = now_local().date()
    def day(m):
        word = m[0]
        if word.startswith(("周", "星期")):
            offset = ("一二三四五六日".index(word[-1].replace("天", "日")) - today.weekday()) % 7
            value = (today + timedelta(days=offset)).isoformat()
        elif word in ("今天", "明天", "后天"):
            value = (today + timedelta(days=("今天", "明天", "后天").index(word))).isoformat()
        else:
            value = word
        patch["date_local"] = value
    take(r"\d{4}-\d\d-\d\d|今天|明天|后天|(?:星期|周)[一二三四五六日天]", day)
    take(r"(\d{1,2}[:：]\d\d)\s*(?:到|至|[-~–—])\s*(\d{1,2}[:：]\d\d)",
         lambda m: patch.update(earliest_start=m[1].replace("：",":").zfill(5), latest_end=m[2].replace("：",":").zfill(5)))
    take(r"(\d+)\s*(?:个)?人", lambda m: patch.update(participants=int(m[1])))
    take(r"(\d+)\s*分钟", lambda m: patch.update(duration_minutes=int(m[1])))
    take(r"(半|一|两|二|\d+)\s*(?:个)?小时", lambda m: patch.update(duration_minutes=
         {"半":30,"一":60,"两":120,"二":120}.get(m[1]) if not m[1].isdigit() else int(m[1])*60))
    take(r"(?:小组)?讨论|自习", lambda m: patch.update(purpose="study" if m[0]=="自习" else "discussion"))
    take(r"(?:必须|仅限|只能)([BCON])(?:楼|座)", lambda m: patch.update(required_building=m[1]))
    take(r"(?:最好(?:在)?|优先|偏好)([BCON])(?:楼|座)", lambda m: patch.update(preferred_building=m[1]))
    take(r"\b([BCON]\d{3})\b|([BCON]\d{3})", lambda m: patch.update(room_id=m[0]))
    take(r"不限楼栋", lambda m: patch.update(required_building=None, preferred_building=None))
    take(r"不需要设备|设备不限", lambda m: patch.update(required_equipment=[]))
    def equipment(m):
        items = list(patch.get("required_equipment", current.get("required_equipment")) or [])
        item = "projector" if "投影" in m[0] else "whiteboard"
        if m[0].startswith(("不要","不需要","不用")):
            items = [x for x in items if x != item]
        elif item not in items:
            items.append(item)
        patch["required_equipment"] = items
    take(r"(?:不需要|不要|不用|需要|要)?(?:投影仪?|白板)(?:了)?", equipment)
    take(r"只(?:坐|乘)电梯|可以走楼梯", lambda m: patch.update(lift_only=m[0]!="可以走楼梯"))
    if re.search("上午|下午|晚上|点", text):
        blockers += ["earliest_start","latest_end"]
        questions.append("请用 24 小时时间明确起止，例如 15:30–19:30。")
        text = re.sub(r"(上午|下午|晚上|\d+点半?|以后|之后)", "", text)
    rest = re.sub(r"(请帮我|帮我|找个?教室|找个?房间|我们|改成|改为|人数|共|要|需要|用|时间是|，|。|、|；|：|[,;\s])", "", text)
    if rest or not (patch or blockers):
        blockers.append("request")
        questions.append("还有未识别的要求。请补充条件；若明确放弃未识别的部分，请输入“撤销未识别要求”，也可核对表单后查询。")
    return Changes(values=Values(**patch), changed_fields=list(patch), unresolved=blockers,
                   resolved=list(patch), question=" ".join(questions))


async def interpret(message, current, history, unresolved, mode):
    if not message.strip() or len(message) > 2000:
        raise ValueError("请输入 1–2000 个字符。")
    if mode != "model":
        return offline(message, current)
    from agents import Agent, OpenAIResponsesModel, Runner, RunConfig
    from openai import AsyncOpenAI
    from app.credentials import resolve_settings
    settings = resolve_settings()
    async with AsyncOpenAI(api_key=settings.api_key) as client, asyncio.timeout(50):
        agent = Agent(name="VenueCoordinator", model=OpenAIResponsesModel(model=settings.model, openai_client=client),
                      output_type=Changes, instructions=(
            "你只提取本轮明确的预约需求变更，输出 changed_fields 和 values。未提及的字段保持。"
            "字段取 Values 的英文名。投影 projector、白板 whiteboard；必需楼栋和偏好分开。"
            "日期按模拟时钟换算。不要猜测人数、用途、时长或起止边界。"
            "歧义或不可表示的要求用 unresolved 字段名或 request，question 用中文追问。"
            "只有当本轮明确解决或撤销旧问题时才列入 resolved。不得静默放宽、确认、写入或声称成功。"))
        context = dict(now=now_local().isoformat(), current=current, history=history[-8:],
                       unresolved=unresolved, message=message)
        result = await Runner.run(agent, json.dumps(context, ensure_ascii=False),
                                  max_turns=1, run_config=RunConfig(tracing_disabled=True))
        return result.final_output
