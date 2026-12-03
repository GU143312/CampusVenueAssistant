from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from app.config import campus_dataset
from app.schemas import BookingGoal, Intent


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
    if any(word in normalized for word in ("我的预约", "查看预约", "预约记录", "已预约")):
        return Intent.LIST_BOOKINGS
    if any(word in normalized for word in ("取消", "撤销")):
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
    if "以后" in text and end is None:
        end_hour = min(start.hour + 6, 22)
        end = time(end_hour, start.minute if end_hour < 22 else 0)
    return start, end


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


def parse_goal(text: str, prior: BookingGoal | None = None) -> BookingGoal:
    start, latest_end = parse_times(text)
    origin_match = re.search(r"(?:从|现在在|我在|靠近)\s*(?:图书馆\s*([123一二三])楼|([BCON](?:\d{3})?)(?:座|栋)?)",text.upper())
    origin = None
    target_text = text
    if origin_match:
        floor, location = origin_match.groups()
        origin = "LIB"+str(cn_number(floor)) if floor else location
        target_text = text[:origin_match.start()]+text[origin_match.end():]
    room = re.search(r"(?<![A-Za-z0-9])([BCON]\d{3})(?!\d)", target_text.upper())
    hard = re.search(r"(?:必须|只要|只能在)\s*([BCON])座",text.upper())
    parsed = BookingGoal(
        origin=origin,lift_only=any(x in text for x in ("只乘电梯","不爬楼","只坐电梯")),
        room_id=room.group(1) if room else None, required_building=hard.group(1) if hard else None,
        purpose="study" if "自习" in text or "self-study" in text.lower() else ("discussion" if any(w in text for w in ("讨论", "开会", "会议")) else None),
        intent=parse_intent(text),
        booking_date=parse_date(text),
        earliest_start=start,
        latest_end=latest_end,
        duration_minutes=parse_duration(text) or ((latest_end.hour*60+latest_end.minute-start.hour*60-start.minute) if start and latest_end and re.search(r"\d:\d{2}\s*[-–—至到]",text) and latest_end>start else None),
        attendees=parse_attendees(text),
        required_features=parse_features(text),
        preferred_buildings=parse_buildings(text),
        flexible_time=not any(phrase in text for phrase in ("只能", "必须这个时间", "时间不能变")),
        priority_note="安静优先" if "安静" in text else ("距离优先" if "距离" in text or "附近" in text else None),
        source_text=text,
    )
    if prior is None:
        return parsed
    merged = prior.model_copy(deep=True)
    merged.intent = parsed.intent if parsed.intent not in {Intent.SEARCH, Intent.HELP} else prior.intent
    for field in ("booking_date", "earliest_start", "latest_end", "duration_minutes", "attendees", "priority_note","room_id","required_building","origin"):
        value = getattr(parsed, field)
        if value is not None:
            setattr(merged, field, value)
    if parsed.required_features:
        merged.required_features = parsed.required_features
    if parsed.preferred_buildings:
        merged.preferred_buildings = parsed.preferred_buildings
    if parsed.purpose is not None:
        merged.purpose = parsed.purpose
    if any(w in text for w in ("可以走楼梯", "可以爬楼", "不用只坐电梯", "不必只乘电梯", "不再只坐电梯")):
        merged.lift_only = False
    elif parsed.lift_only:
        merged.lift_only = True
    if any(w in text for w in ("时间可以调整", "时间灵活")):
        merged.flexible_time = True
    elif not parsed.flexible_time:
        merged.flexible_time = False
    merged.source_text = f"{prior.source_text}\n{text}".strip()
    return merged


def extract_booking_id(text: str) -> str | None:
    match = re.search(r"\b(BK-[A-Z0-9]+)\b", text.upper())
    return match.group(1) if match else None


def extract_preference_building(text: str) -> str | None:
    buildings = parse_buildings(text)
    return buildings[0] if buildings else None

