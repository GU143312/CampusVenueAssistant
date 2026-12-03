"""Shared, framework-independent requirements and edit contract."""
from datetime import date, datetime, time
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


LABELS = {
    "date": "日期", "start": "开始时间", "end": "最晚结束", "duration": "使用时长（分钟）",
    "people": "人数", "purpose": "用途", "equipment": "必需设备", "room": "房间",
    "building": "必须楼栋", "preferred_building": "偏好楼栋", "flexible": "允许时间窗内调整",
    "socket_type": "插座类型", "socket_min": "最低插座数量", "socket_mode": "插座必须／偏好",
    "origin": "出发位置", "destination": "目的地", "departure": "实际出发时间",
    "lift_only": "只乘电梯", "travel_max": "通勤上限（分钟）", "travel_priority": "通勤最短优先",
    "arrival": "最晚抵达", "duration_mode": "时长口径", "allow_split": "接受最多两间分段",
}
OPTIONAL_DEFAULTS = {"equipment": [], "room": None, "building": None, "preferred_building": None,
    "flexible": False, "socket_type": None, "socket_min": None, "socket_mode": None,
    "origin": None, "destination": None, "departure": None, "lift_only": False, "travel_max": None,
    "travel_priority": False, "arrival": None, "duration_mode": "net", "allow_split": False}
CHOICES = {"purpose": ["study", "discussion"], "building": ["B", "C", "O", "N"],
    "preferred_building": ["B", "C", "O", "N"], "socket_type": ["CN", "HK", "any"],
    "socket_mode": ["required", "preferred"], "duration_mode": ["net", "window"]}
BOOLEANS = {"flexible", "lift_only", "travel_priority", "allow_split"}
QUESTIONS = {"date": "哪一天使用？", "start": "几点开始？请说明上午或晚上。", "end": "最晚几点结束？",
    "duration": "实际需要使用多长时间？", "people": "一共几个人？", "purpose": "自习还是小组讨论？",
    "origin": "从哪里出发？可填房号、楼栋入口或LIB1—LIB3。", "destination": "要去哪个房间或楼栋？",
    "departure": "实际几点出发？", "room": "要查看哪个房间？", "duration_mode": "是限定时间窗，还是要求净使用满这个时长？"}


class FieldChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str
    value_json: str
    evidence: str


class UnresolvedRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str
    evidence: str
    reason: str


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: list[FieldChange] = Field(default_factory=list)
    unresolved: list[UnresolvedRequirement] = Field(default_factory=list)


class MessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=8, max_length=100)
    user_id: str = Field(min_length=8, max_length=100)
    message: str = Field(min_length=1, max_length=1200)
    version: int = Field(ge=0)
    request_id: str = Field(min_length=8, max_length=100)


class EditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=8, max_length=100)
    user_id: str = Field(min_length=8, max_length=100)
    version: int = Field(ge=0)
    field: str
    value: str
    request_id: str = Field(min_length=8, max_length=100)


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=8, max_length=100)
    user_id: str = Field(min_length=8, max_length=100)
    version: int = Field(ge=0)
    action_id: str
    candidate_id: str | None = None


def validate_value(key, value):
    if key not in LABELS:
        raise ValueError("不支持的需求字段")
    if value is None:
        return None
    if key in BOOLEANS:
        if type(value) is not bool:
            raise ValueError("请选择是或否")
    elif key in {"people", "duration", "socket_min", "travel_max"}:
        maximum = {"people":100, "duration":840, "socket_min":100, "travel_max":120}[key]
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"请输入1至{maximum}的整数")
        if key == "duration" and (value < 30 or value % 15):
            raise ValueError("时长至少30分钟，按15分钟递增")
    elif key == "date":
        value = date.fromisoformat(value).isoformat()
    elif key in {"start", "end", "departure", "arrival"}:
        clock = time.fromisoformat(value)
        if clock.tzinfo or clock.second or clock.microsecond:
            raise ValueError("请使用本地HH:MM时间")
        value = clock.strftime("%H:%M")
    elif key in CHOICES:
        if value not in CHOICES[key]:
            raise ValueError("请选择支持的选项")
    elif key in {"room", "origin", "destination"}:
        import re
        value = str(value).strip().upper()
        pattern = r"[BCON]\d{3}" if key == "room" else r"(?:[BCON](?:[1-8](?:\d{2})?)?|LIB[1-3])"
        if not re.fullmatch(pattern, value):
            raise ValueError("位置需为有效房号、楼栋入口或LIB1—LIB3")
    elif key == "equipment":
        if not isinstance(value, list) or any(v not in ("projector", "whiteboard") for v in value):
            raise ValueError("当前支持投影和白板；其他设备无法核验")
        value = list(dict.fromkeys(value))
    return value


def empty_state():
    return {"version": 0, "fields": {}, "unresolved": {}, "info": None, "history": [],
            "last_response": None, "requests": [], "last_kind": "booking"}


def values(state):
    return {**OPTIONAL_DEFAULTS, **{k: v["value"] for k, v in state["fields"].items()}}


def checklist(state):
    rows = []
    for key, label in LABELS.items():
        if key == "destination":
            continue  # Independent query destinations never overwrite a booking.
        item = state["fields"].get(key)
        issue = state["unresolved"].get(key)
        required = key in {"date", "start", "duration", "people", "purpose"}
        rows.append({"field":key, "label":label, "value":item["value"] if item else None,
            "status":issue["status"] if issue else ("已明确" if item else "待补充" if required else "未设要求"),
            "source":item.get("source", "") if item else "", "reason":issue["reason"] if issue else "",
            "choices":issue.get("choices", []) if issue else [], "evidence":item.get("evidence", "已知") if item else "未知"})
    for key, issue in state["unresolved"].items():
        if key not in LABELS:
            rows.append({"field":key,"label":"待解决的问题","value":None, **issue, "source":"", "evidence":"未知"})
    return rows
