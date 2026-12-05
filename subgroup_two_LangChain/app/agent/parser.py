from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from app.config import campus_dataset
from app.schemas import (
    BookingGoal,
    EvidenceStatus,
    FieldStatus,
    Intent,
    RequirementState,
    RequirementStrength,
)


CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
WEEKDAYS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
FEATURE_ALIASES = {
    "投影": ("投影", "投影仪", "大屏"),
    "白板": ("白板",),
    "视频会议": ("视频会议", "远程会议", "摄像头"),
}


def cn_number(raw: str) -> int:
    value = raw.strip()
    if value.isdigit():
        return int(value)
    if value == "十":
        return 10
    if "十" in value:
        left, _, right = value.partition("十")
        tens = CN_DIGITS.get(left, 1) if left else 1
        ones = CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(value) == 1 and value in CN_DIGITS:
        return CN_DIGITS[value]
    raise ValueError(f"无法解析数字：{raw}")


def _parse_clock(prefix: str | None, hour_raw: str, minute_raw: str | None) -> time:
    hour = cn_number(hour_raw)
    if minute_raw in (None, "", "整"):
        minute = 0
    elif minute_raw == "半":
        minute = 30
    elif minute_raw == "一刻":
        minute = 15
    elif minute_raw == "三刻":
        minute = 45
    else:
        minute = cn_number(minute_raw.removesuffix("分"))
    if prefix in {"下午", "晚上"} and hour < 12:
        hour += 12
    if prefix == "中午" and hour < 11:
        hour += 12
    if prefix in {"凌晨", "早上", "上午"} and hour == 12:
        hour = 0
    return time(hour=hour, minute=minute)


def parse_intent(text: str) -> Intent:
    normalized = text.strip().lower()
    if any(word in normalized for word in ("帮助", "怎么用", "能做什么", "help")):
        return Intent.HELP
    if "记住" in normalized and any(token in normalized.upper() for token in ("A座", "B座", "C座", "D座", "图书馆","O座","N座")):
        return Intent.REMEMBER_PREFERENCE
    if "插座" in normalized and re.search(r"[BCON]\d{3}", normalized.upper()) and not any(
        word in normalized for word in ("预约", "帮我订", "要求", "至少", "优先")
    ):
        return Intent.ROOM_INFO
    if any(word in normalized for word in ("课表", "整日安排", "当天安排")):
        return Intent.TIMETABLE
    if any(word in normalized for word in ("要多久", "怎么走", "通勤", "步行多久")) and re.search(
        r"[BCON]\d{0,3}|图书馆", normalized.upper()
    ):
        return Intent.COMMUTE
    if any(word in normalized for word in ("我的预约", "查看预约", "预约记录", "已预约")):
        return Intent.LIST_BOOKINGS
    if any(word in normalized for word in ("取消", "撤销")) and not any(
        phrase in normalized for phrase in ("取消插座要求", "撤销插座要求", "取消设备要求", "取消楼栋要求")
    ):
        return Intent.CANCEL
    if any(word in normalized for word in ("预约", "帮我订", "订一间", "预定")):
        return Intent.BOOK
    return Intent.SEARCH


def parse_date(text: str, today: date | None = None) -> date | None:
    today = today or campus_dataset.scenario_now().date()
    iso_match = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?", text)
    if iso_match:
        return date(*(int(part) for part in iso_match.groups()))
    month_day = re.search(r"(\d{1,2})月(\d{1,2})日", text)
    if month_day:
        candidate = date(today.year, int(month_day.group(1)), int(month_day.group(2)))
        if candidate < today:
            candidate = candidate.replace(year=today.year + 1)
        return candidate
    if "后天" in text:
        return today + timedelta(days=2)
    if "明天" in text:
        return today + timedelta(days=1)
    if "今天" in text:
        return today
    weekday = re.search(r"(下周)?(?:周|星期)([一二三四五六日天])", text)
    if weekday:
        target = WEEKDAYS[weekday.group(2)]
        if weekday.group(1):
            monday = today - timedelta(days=today.weekday())
            return monday + timedelta(days=7 + target)
        delta = (target - today.weekday()) % 7
        if delta == 0:
            delta = 7
        return today + timedelta(days=delta)
    return None


def parse_times(text: str) -> tuple[time | None, time | None]:
    colon_range = re.search(
        r"(?:(上午|下午|晚上|中午|早上)\s*)?(\d{1,2}):(\d{2})\s*(?:-|–|—|到|至)\s*"
        r"(?:(上午|下午|晚上|中午|早上)\s*)?(\d{1,2}):(\d{2})",
        text,
    )
    if colon_range:
        start_prefix, sh, sm, end_prefix, eh, em = colon_range.groups()
        start = _parse_clock(start_prefix, sh, sm)
        end = _parse_clock(end_prefix or start_prefix, eh, em)
        return start, end

    colon_single = re.search(r"(?:(上午|下午|晚上|中午|早上)\s*)?(\d{1,2}):(\d{2})", text)
    chinese_tokens = list(
        re.finditer(
            r"(凌晨|早上|上午|中午|下午|晚上)?\s*"
            r"(\d{1,2}|[一二三四五六七八九十两]+)\s*[点时]"
            r"(?:(半|一刻|三刻|\d{1,2}|[一二三四五六七八九十两]+)分?)?",
            text,
        )
    )
    clocks: list[tuple[time, int, int]] = []
    if colon_single:
        clocks.append(
            (
                _parse_clock(colon_single.group(1), colon_single.group(2), colon_single.group(3)),
                colon_single.start(),
                colon_single.end(),
            )
        )
    for token in chinese_tokens:
        clocks.append((_parse_clock(token.group(1), token.group(2), token.group(3)), token.start(), token.end()))
    clocks.sort(key=lambda item: item[1])

    if not clocks:
        if "下午" in text:
            return time(13, 0), time(18, 0)
        if "上午" in text:
            return time(8, 0), time(12, 0)
        if "晚上" in text:
            return time(18, 0), time(22, 0)
        return None, None

    if len(clocks) == 1 and "最晚" in text[: clocks[0][1] + 1]:
        return None, clocks[0][0]

    start = clocks[0][0]
    end: time | None = None
    if len(clocks) >= 2:
        between = text[clocks[0][2] : clocks[1][1]]
        if any(separator in between for separator in ("-", "–", "—", "到", "至", "~")):
            end = clocks[1][0]
    latest_match = re.search(r"最晚.{0,8}(?:结束|之前|前)", text)
    if latest_match and len(clocks) >= 2:
        end = clocks[-1][0]
    return start, end


def parse_labeled_time(text: str, label_pattern: str) -> time | None:
    before = re.search(
        rf"(凌晨|早上|上午|中午|下午|晚上)?\s*(\d{{1,2}}|[一二三四五六七八九十两]+)\s*[点时]"
        rf"(?:(半|一刻|三刻|\d{{1,2}}|[一二三四五六七八九十两]+)分?)?.{{0,5}}(?:{label_pattern})",
        text,
    )
    if before:
        return _parse_clock(before.group(1), before.group(2), before.group(3))
    after = re.search(
        rf"(?:{label_pattern}).{{0,5}}?(凌晨|早上|上午|中午|下午|晚上)?\s*"
        rf"(\d{{1,2}}|[一二三四五六七八九十两]+)\s*[点时]"
        rf"(?:(半|一刻|三刻|\d{{1,2}}|[一二三四五六七八九十两]+)分?)?",
        text,
    )
    return _parse_clock(after.group(1), after.group(2), after.group(3)) if after else None


def parse_duration(text: str) -> int | None:
    mixed = re.search(r"(?<![A-Za-z0-9])(\d+|[一二三四五六七八九十两]+)\s*个?半小时", text)
    if mixed:
        return cn_number(mixed.group(1)) * 60 + 30
    if re.search(r"半\s*个?小时", text):
        return 30
    hour_match = re.search(r"(\d+(?:\.5)?|[一二三四五六七八九十两]+)\s*个?小时", text)
    if hour_match:
        raw = hour_match.group(1)
        if raw.endswith(".5"):
            return int(float(raw) * 60)
        return cn_number(raw) * 60 + (30 if text[hour_match.end():].lstrip().startswith("半") else 0)
    minute_match = re.search(r"(\d+|[一二三四五六七八九十两]+)\s*分钟", text)
    if minute_match:
        return cn_number(minute_match.group(1))
    return None


def parse_attendees(text: str) -> int | None:
    match = re.search(r"(\d+|[一二三四五六七八九十两]+)\s*(?:个)?(?:人|位)", text)
    return cn_number(match.group(1)) if match else None


def parse_buildings(text: str) -> list[str]:
    result = [f"{item.upper()}座" for item in re.findall(r"(?<![A-Za-z])([A-Fa-fONon])\s*(?:座|栋|楼)", text)]
    if "图书馆" in text:
        result.append("图书馆")
    return list(dict.fromkeys(result))


def parse_features(text: str) -> list[str]:
    result: list[str] = []
    for canonical, aliases in FEATURE_ALIASES.items():
        if any(alias in text for alias in aliases):
            result.append(canonical)
    return result


def parse_location(raw: str) -> str | None:
    text = raw.upper()
    library = re.search(r"图书馆\s*([123一二三])\s*楼", text)
    if library:
        return "LIB" + str(cn_number(library.group(1)))
    room = re.search(r"(?<![A-Z0-9])([BCON]\d{3})(?!\d)", text)
    if room:
        return room.group(1)
    building = re.search(r"(?<![A-Z])([BCON])\s*(?:座|栋|楼|入口)?", text)
    return building.group(1) if building else None


def parse_commute_locations(text: str) -> tuple[str | None, str | None]:
    match = re.search(r"从\s*(.+?)\s*(?:到|去|前往)\s*(.+?)(?:，|,|。|；|;|要多久|怎么走|$)", text)
    if not match:
        return None, None
    return parse_location(match.group(1)), parse_location(match.group(2))


def parse_socket_requirement(
    text: str,
) -> tuple[str | None, int | None, RequirementStrength, bool]:
    socket_type = None
    if any(word in text for word in ("国标", "新国标")):
        socket_type = "New CN"
    elif any(word in text for word in ("港标", "英标", "香港插座")):
        socket_type = "HK"
    count_match = re.search(r"(?:至少|最少|不少于)\s*(\d+|[一二三四五六七八九十两]+)\s*个?\s*(?:国标|港标|英标)?插座", text)
    count = cn_number(count_match.group(1)) if count_match else None
    preferred = any(word in text for word in ("优先", "尽量", "最好", "插座多"))
    strength = RequirementStrength.PREFERRED if preferred else RequirementStrength.REQUIRED
    return socket_type, count, strength, "插座多" in text


def _has_ambiguous_clock(text: str) -> tuple[bool, int | None, int]:
    match = re.search(
        r"(?<![\d:])(?<!凌晨)(?<!早上)(?<!上午)(?<!中午)(?<!下午)(?<!晚上)"
        r"(\d{1,2}|[一二三四五六七八九十两]+)\s*[点时]"
        r"(?:(半|一刻|三刻|\d{1,2}|[一二三四五六七八九十两]+)分?)?",
        text,
    )
    if not match:
        return False, None, 0
    hour = cn_number(match.group(1))
    minute_raw = match.group(2)
    minute = 30 if minute_raw == "半" else 15 if minute_raw == "一刻" else 45 if minute_raw == "三刻" else cn_number(minute_raw) if minute_raw else 0
    return 1 <= hour <= 11, hour, minute


def _state(
    value: object,
    *,
    required: bool,
    source: str | None,
    strength: RequirementStrength = RequirementStrength.REQUIRED,
) -> RequirementState:
    if value is None or value == []:
        return RequirementState(
            value=value,
            status=FieldStatus.MISSING if required else FieldStatus.NOT_REQUIRED,
            source=source,
            strength=strength,
        )
    return RequirementState(value=value, status=FieldStatus.CONFIRMED, source=source, strength=strength)


def refresh_field_states(goal: BookingGoal, latest_message: str) -> None:
    previous = dict(goal.field_states)

    def keep_source(field: str, state: RequirementState) -> RequirementState:
        old = previous.get(field)
        if old and old.value == state.value and old.source:
            state.source = old.source
        return state

    goal.field_states.update(
        {
            "booking_date": keep_source("booking_date", _state(goal.booking_date, required=True, source=latest_message)),
            "earliest_start": keep_source("earliest_start", _state(goal.earliest_start, required=True, source=latest_message)),
            "duration_minutes": keep_source("duration_minutes", _state(goal.duration_minutes, required=True, source=latest_message)),
            "attendees": keep_source("attendees", _state(goal.attendees, required=True, source=latest_message)),
            "purpose": keep_source("purpose", _state(goal.purpose, required=True, source=latest_message)),
            "room_id": keep_source("room_id", _state(goal.room_id, required=False, source=latest_message)),
            "required_building": keep_source("required_building", _state(goal.required_building, required=False, source=latest_message)),
            "required_features": keep_source("required_features", _state(goal.required_features, required=False, source=latest_message)),
            "socket_requirement": keep_source("socket_requirement", _state(
                {"type": goal.socket_type, "minimum": goal.socket_min_count}
                if goal.socket_type or goal.socket_min_count
                else None,
                required=False,
                source=latest_message,
                strength=goal.socket_strength,
            )),
            "commute_limit": keep_source("commute_limit", _state(goal.max_travel_minutes, required=False, source=latest_message)),
        }
    )


def _goal_signature(goal: BookingGoal) -> tuple[object, ...]:
    return (
        goal.booking_date,
        goal.earliest_start,
        goal.latest_end,
        goal.duration_minutes,
        goal.attendees,
        goal.purpose,
        goal.origin,
        goal.destination,
        goal.lift_only,
        goal.room_id,
        goal.required_building,
        tuple(goal.required_features),
        goal.socket_type,
        goal.socket_min_count,
        goal.socket_strength,
        goal.prefer_more_sockets,
        tuple(goal.preferred_buildings),
        goal.max_travel_minutes,
        goal.latest_arrival,
        goal.duration_semantics,
        goal.accept_split,
    )


def parse_goal(text: str, prior: BookingGoal | None = None) -> BookingGoal:
    start, latest_end = parse_times(text)
    ambiguous, ambiguous_hour, ambiguous_minute = _has_ambiguous_clock(text)
    prior_ambiguity = prior.field_states.get("earliest_start") if prior else None
    explicit_clock = re.search(
        r"(?:\d{1,2}|[一二三四五六七八九十两]+)\s*[点时](?:半|一刻|三刻|\d{1,2}分?)?",
        text,
    )
    if prior_ambiguity and prior_ambiguity.status == FieldStatus.AMBIGUOUS and not explicit_clock:
        options = prior_ambiguity.ambiguity_options
        if "晚上" in text or "下午" in text:
            selected = next((item for item in options if int(item[:2]) >= 12), None)
            start = time.fromisoformat(selected) if selected else start
            ambiguous = False
        elif any(word in text for word in ("上午", "早上", "早晨")):
            selected = next((item for item in options if int(item[:2]) < 12), None)
            start = time.fromisoformat(selected) if selected else start
            ambiguous = False
    origin_match = re.search(r"(?:从|现在在|我在|靠近)\s*(?:图书馆\s*([123一二三])楼|([BCON](?:\d{3})?)(?:座|栋)?)", text.upper())
    origin = None
    target_text = text
    if origin_match:
        floor, location = origin_match.groups()
        origin = "LIB"+str(cn_number(floor)) if floor else location
        target_text = text[:origin_match.start()]+text[origin_match.end():]
    room = re.search(r"(?<![A-Za-z0-9])([BCON]\d{3})(?!\d)", target_text.upper())
    hard = re.search(r"(?:必须|只要|只能在)\s*([BCON])座", text.upper())
    purpose = "study" if "自习" in text or "self-study" in text.lower() else "discussion" if any(word in text for word in ("讨论", "开会", "会议", "小组")) else None
    socket_type, socket_count, socket_strength, prefer_more_sockets = parse_socket_requirement(text)
    max_travel = re.search(r"(?:通勤|步行|路上)?\s*(?:最多|不超过|至多)\s*(\d+|[一二三四五六七八九十两]+)\s*分钟", text)
    departure_time = parse_labeled_time(text, r"出发")
    latest_arrival = parse_labeled_time(text, r"(?:最晚)?到达|准时到场")
    duration = parse_duration(text)
    if (
        duration is None
        and start
        and latest_end
        and latest_end > start
        and not any(word in text for word in ("期间", "时间窗", "窗口"))
        and re.search(r"(?:\d:\d{2}|[点时]).{0,4}[-–—至到]", text)
    ):
        duration = latest_end.hour * 60 + latest_end.minute - start.hour * 60 - start.minute
    positive_features = [
        feature
        for feature in parse_features(text)
        if not re.search(rf"(?:不需要|不要|取消|撤销).{{0,4}}{feature}", text)
    ]
    parsed = BookingGoal(
        origin=origin,
        lift_only=any(x in text for x in ("只乘电梯", "不爬楼", "只坐电梯")),
        departure_time=departure_time,
        latest_arrival=latest_arrival,
        room_id=room.group(1) if room else None,
        required_building=hard.group(1) if hard else None,
        purpose=purpose,
        intent=parse_intent(text),
        booking_date=parse_date(text),
        earliest_start=None if ambiguous else start,
        latest_end=latest_end,
        duration_minutes=duration,
        attendees=parse_attendees(text),
        required_features=positive_features,
        socket_type=socket_type,
        socket_min_count=socket_count,
        socket_strength=socket_strength,
        prefer_more_sockets=prefer_more_sockets,
        preferred_buildings=parse_buildings(text),
        flexible_time=not any(phrase in text for phrase in ("只能", "必须这个时间", "时间不能变")),
        max_travel_minutes=cn_number(max_travel.group(1)) if max_travel else None,
        duration_semantics="window" if any(word in text for word in ("期间", "时间窗", "窗口")) else "net_use",
        accept_split=False if any(word in text for word in ("不换教室", "不能换教室", "不接受分段")) else None,
        priority_note="安静优先" if "安静" in text else ("距离优先" if "距离" in text or "附近" in text else None),
        source_text=text,
    )
    if prior is None:
        merged = parsed
    else:
        before = _goal_signature(prior)
        merged = prior.model_copy(deep=True)
        merged.intent = parsed.intent if parsed.intent not in {Intent.SEARCH, Intent.HELP} else prior.intent
        for field in (
            "booking_date", "earliest_start", "latest_end", "duration_minutes", "attendees",
            "purpose", "priority_note", "room_id", "required_building", "origin",
            "socket_type", "socket_min_count", "max_travel_minutes", "latest_arrival", "departure_time",
            "accept_split",
        ):
            value = getattr(parsed, field)
            if value is not None:
                setattr(merged, field, value)
        if parsed.required_features:
            merged.required_features = list(dict.fromkeys(merged.required_features + parsed.required_features))
        if parsed.preferred_buildings:
            merged.preferred_buildings = parsed.preferred_buildings
        if parsed.socket_type or parsed.socket_min_count or "插座多" in text:
            merged.socket_strength = parsed.socket_strength
            merged.prefer_more_sockets = parsed.prefer_more_sockets
        if parsed.lift_only:
            merged.lift_only = True
        if any(word in text for word in ("期间", "时间窗", "窗口")):
            merged.duration_semantics = "window"
        elif any(word in text for word in ("实际使用", "净用", "用满")):
            merged.duration_semantics = "net_use"
        if any(word in text for word in ("可以走楼梯", "能走楼梯", "不限电梯", "可以爬楼", "不用只坐电梯", "不必只乘电梯", "不再只坐电梯")):
            merged.lift_only = False
        if any(word in text for word in ("不限楼栋", "取消楼栋要求", "撤销楼栋要求")):
            merged.required_building = None
            merged.preferred_buildings = []
        for feature in FEATURE_ALIASES:
            if re.search(rf"(?:不需要|不要|取消|撤销).{{0,4}}{feature}", text):
                merged.required_features = [item for item in merged.required_features if item != feature]
        if any(word in text for word in ("取消插座要求", "撤销插座要求", "不限制插座")):
            merged.socket_type = None
            merged.socket_min_count = None
            merged.prefer_more_sockets = False
        if any(phrase in text for phrase in ("只能", "必须这个时间", "时间不能变")):
            merged.flexible_time = False
        elif any(phrase in text for phrase in ("时间可以调整", "时间灵活", "可以换时间")):
            merged.flexible_time = True
        merged.source_text = f"{prior.source_text}\n{text}".strip()
        if _goal_signature(merged) != before:
            merged.version = prior.version + 1

    refresh_field_states(merged, text)
    if ambiguous and ambiguous_hour is not None:
        morning = time(ambiguous_hour, ambiguous_minute).isoformat(timespec="minutes")
        evening_hour = ambiguous_hour + 12 if ambiguous_hour < 12 else ambiguous_hour
        evening = time(evening_hour, ambiguous_minute).isoformat(timespec="minutes")
        merged.earliest_start = None
        merged.field_states["earliest_start"] = RequirementState(
            value=None,
            status=FieldStatus.AMBIGUOUS,
            source=text,
            ambiguity_options=[morning, evening],
            reason=f"“{ambiguous_hour}点”未说明上午或晚上",
        )
    if "以后" in text and latest_end is None:
        merged.field_states["latest_end"] = RequirementState(
            value=None,
            status=FieldStatus.MISSING,
            source=text,
            reason="“以后”缺少最晚结束时间或明确时长边界",
        )
    return merged


def extract_booking_id(text: str) -> str | None:
    match = re.search(r"\b(BK-[A-Z0-9]+)\b", text.upper())
    return match.group(1) if match else None


def extract_preference_building(text: str) -> str | None:
    buildings = parse_buildings(text)
    return buildings[0] if buildings else None

