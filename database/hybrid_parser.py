"""Conservative Chinese fallback extraction; ambiguity remains explicit data."""
import json
import re
from datetime import date, timedelta

from hybrid_contract import LABELS, validate_value, values

NUM = r"(?:\d+|[零一二三四五六七八九十两]+)"
PERIOD = r"(?:凌晨|早上|上午|中午|下午|晚上)"
LOCATION = r"(?:LIB[1-3]|[BCON](?:[1-8](?:\d{2})?)?)"


def number(raw):
    if raw.isdigit():
        return int(raw)
    digits = dict(zip("零一二三四五六七八九", range(10))) | {"两":2}
    if "十" in raw:
        left, right = raw.split("十")
        return digits.get(left, 1) * 10 + digits.get(right, 0)
    return digits[raw]


def intent(text, state):
    command = text.split(maxsplit=1)[:1]
    if command and command[0] in {"/规则", "/同意记住", "/查看偏好", "/清除偏好"}:
        return "experiment"
    if re.search(r"(取消|撤销).*(插座|投影|白板|楼栋|电梯|限制|要求|偏好)", text):
        return "booking"
    if re.search(r"取消|撤销", text):
        return "cancel"
    if re.search(r"我的预约|预约记录|已预约", text):
        return "list"
    if re.search(r"用于预约|应用到预约|按这个.*预约", text):
        return "apply_info"
    if re.search(r"课表|整日|全天.*安排", text):
        return "schedule"
    if re.search(r"要多久|多长时间能到|通勤查询|路程多久|怎么走", text):
        return "travel"
    if "插座" in text and re.search(r"有几个|什么插座|哪种|查询|查看|有没有|插座情况", text) and not re.search(r"预约|预订|自习|讨论", text):
        return "sockets"
    if re.search(r"帮助|怎么用|能做什么", text):
        return "help"
    info = state.get("info")
    if info and info.get("pending") and not re.search(r"预约|预订|自习|讨论|改.*人", text):
        return info["kind"]
    return "booking"


def extract(text, state, now, kind="booking", proposal=None):
    changes, issues = {}, {}
    current = values(state)

    def set_value(key, value, source=text, evidence="已知"):
        try:
            changes[key] = {"value":validate_value(key,value), "source":source, "evidence":evidence}
            issues.pop(key, None)
        except (ValueError, TypeError, KeyError):
            issues[key] = {"status":"不符合规则", "reason":f"请检查{LABELS[key]}的格式或支持范围。"}

    # Model output is a suggestion, bounded by the current utterance and field schema.
    # Deterministic evidence below always wins, particularly ambiguous clocks and explicit removals.
    if proposal:
        for change in proposal.get("changes", []):
            if change.get("field") in LABELS and change.get("evidence") and change["evidence"] in text:
                try:
                    set_value(change["field"], json.loads(change["value_json"]), change["evidence"])
                    if change["field"] in changes:
                        changes[change["field"]]["model_suggestion"] = True
                except (ValueError, TypeError):
                    issues[change["field"]] = {"status":"有歧义", "reason":"模型提取无法验证，请在清单中核对该字段。"}
        for item in proposal.get("unresolved", []):
            if isinstance(item,dict) and item.get("evidence") and item["evidence"] in text and item.get("field") in {*LABELS,"unsupported"}:
                issues[item["field"]] = {"status":"有歧义", "reason":item.get("reason","请核对这项要求")[:240]}

    try:
        match = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?", text)
        short = re.search(r"(?<!\d)(\d{1,2})月(\d{1,2})日?", text)
        if match:
            set_value("date", date(*map(int,match.groups())).isoformat())
        elif short:
            set_value("date", date(now.year, *map(int,short.groups())).isoformat())
        elif any(w in text for w in ("今天","明天","后天")):
            offset = 2 if "后天" in text else 1 if "明天" in text else 0
            set_value("date", (now.date()+timedelta(days=offset)).isoformat(), "按页面时间基准换算："+text)
        else:
            weekday = re.search(r"(下周|这周|本周|周|星期)([一二三四五六日天])", text)
            if weekday:
                target = "一二三四五六日".index(weekday[2].replace("天","日"))
                day = now.date() - timedelta(days=now.weekday()) + timedelta(days=target)
                if weekday[1] == "下周" or (weekday[1] in ("周","星期") and day < now.date()):
                    day += timedelta(days=7)
                set_value("date", day.isoformat(), "按页面时间基准换算："+text)
    except ValueError:
        issues["date"] = {"status":"不符合规则","reason":"日期不存在，请重新输入。"}

    token_pattern = rf"(?P<period>{PERIOD})?\s*(?P<hour>{NUM})(?:(?P<colon>[:：])(?P<minute>\d{{2}})|点(?P<cnminute>半|一刻|三刻|{NUM}分?)?)"
    tokens = list(re.finditer(token_pattern, text))
    inherited_period = None
    generic_count = 0
    for token in tokens:
        prefix = text[max(0,token.start()-7):token.start()]
        suffix = text[token.end():token.end()+4]
        key = "start"
        if kind == "travel" or "出发" in prefix or suffix.startswith("出发"):
            key = "departure"
        elif ("抵达" in prefix or "到达" in prefix or suffix.startswith(("到场","到达","抵达"))):
            key = "arrival"
        elif "最晚" in prefix or "结束" in prefix or suffix.startswith("结束"):
            key = "end"
        elif generic_count:
            key = "end"
        if key in ("start","end"):
            generic_count += 1
        raw_h = token["hour"]
        h = number(raw_h)
        raw_m = token["minute"] or token["cnminute"] or "0"
        minute = {"半":30,"一刻":15,"三刻":45}.get(raw_m)
        if minute is None:
            minute = number(raw_m.removesuffix("分"))
        period = token["period"] or inherited_period
        inherited_period = period
        if not period and 1 <= h <= 12 and not (token["colon"] and raw_h.startswith("0")):
            options = [f"{h % 12:02}:{minute:02}", f"{h % 12 + 12:02}:{minute:02}"]
            if h == 12:
                options = [f"12:{minute:02}",f"00:{minute:02}"]
            changes.pop(key, None)
            issues[key] = {"status":"有歧义", "reason":f"{token.group().strip()}是上午还是晚上？", "choices":options}
            continue
        if period in ("下午","晚上","中午") and h < 12:
            h += 12
        if period in ("凌晨","早上","上午") and h == 12:
            h = 0
        set_value(key, f"{h:02}:{minute:02}")

    period_reply = re.search(PERIOD, text)
    if not tokens and period_reply:
        for key in ("start", "end", "departure", "arrival"):
            issue = state.get("unresolved", {}).get(key, {})
            choices = issue.get("choices", [])
            if len(choices) == 2:
                afternoon = period_reply.group() in ("下午","晚上","中午")
                selection = next((c for c in choices if (int(c[:2]) >= 12) == afternoon), None)
                if selection:
                    set_value(key, selection, "对上一轮歧义的回答："+text)
                    break

    if "现在" in text and (kind == "travel" or "出发" in text):
        set_value("departure", now.strftime("%H:%M"), "页面时间基准："+now.isoformat())
        set_value("date", now.date().isoformat(), "页面时间基准："+now.isoformat())
    if re.search(r"以后|之后|时间窗|期间|之间", text) or (generic_count >= 2 and "start" in changes and "end" in changes):
        set_value("flexible", True)
    if re.search(r"只能这个时间|固定开始|准时开始", text):
        set_value("flexible", False)

    people = re.search(rf"({NUM})\s*个?(?:人|位)", text)
    if people:
        set_value("people", number(people[1]))
    if re.search(r"自习|self.study", text, re.I):
        set_value("purpose", "study")
    elif re.search(r"讨论|开会|会议", text):
        set_value("purpose", "discussion")

    # Do not interpret journey limits as room-use duration.
    duration_text = re.sub(rf"(?:通勤|步行|走路|路程).{{0,8}}?({NUM})\s*分钟", "", text)
    mixed = re.search(rf"(?<![A-Za-z0-9])({NUM})个?半小时", duration_text)
    hours = re.search(rf"(?<![A-Za-z0-9])({NUM}|\d+\.5)\s*个?小时(半)?", duration_text)
    minutes = re.search(rf"({NUM})\s*分钟", duration_text)
    if kind == "booking":
        if mixed:
            set_value("duration", number(mixed[1])*60+30)
        elif re.search(r"半个?小时", duration_text):
            set_value("duration",30)
        elif hours:
            set_value("duration",int(float(hours[1])*60) if "." in hours[1] else number(hours[1])*60+(30 if hours[2] else 0))
        elif minutes:
            set_value("duration",number(minutes[1]))
        if re.search(r"净用|实际.*(?:用满|使用满|学习满)|净使用",text):
            set_value("duration_mode", "net")
        elif re.search(r"时间窗|期间|之间", text):
            set_value("duration_mode", "window")

    upper = text.upper().replace("座入口", "").replace("栋入口", "")
    upper = re.sub(r"图书馆([一二三123])楼", lambda m: "LIB"+str(number(m[1])), upper)
    locs = list(re.finditer(rf"(?<![A-Z0-9]){LOCATION}(?![A-Z0-9])", upper))
    origin_match = re.search(rf"(?:从|现在在|我在|出发位置[：:]?)\s*({LOCATION})", upper)
    if origin_match:
        set_value("origin",origin_match[1])
    if kind == "travel":
        dest = re.search(rf"(?:到|去)\s*({LOCATION})",upper)
        if dest: set_value("destination",dest[1])
    else:
        rooms = [m.group() for m in locs if re.fullmatch(r"[BCON]\d{3}",m.group()) and not (origin_match and origin_match.start() <= m.start() < origin_match.end())]
        if rooms: set_value("room",rooms[-1])
    building = re.search(r"(?:必须|只能|只要|只在|必须在)\s*([BCON])(?:座|栋|楼)", upper)
    pref = re.search(r"(?:最好|偏好|优先|喜欢)(?:在)?\s*([BCON])(?:座|栋|楼)", upper)
    if building: set_value("building", building[1])
    if pref: set_value("preferred_building",pref[1])
    if re.search(r"取消楼栋偏好|没有楼栋偏好",text): set_value("preferred_building",None)
    if re.search(r"不限(?:房间|教室)|取消指定房间",text): set_value("room",None)
    if re.search(r"不限楼栋|取消楼栋要求",text): set_value("building",None)

    equipment = list(current.get("equipment") or [])
    for label, code in (("投影","projector"),("白板","whiteboard")):
        if label in text:
            if re.search(rf"(?:不需要|不要|不用|取消|去掉).{{0,3}}{label}",text):
                equipment = [e for e in equipment if e != code]
            elif code not in equipment: equipment.append(code)
            set_value("equipment",equipment)
    if re.search(r"无需设备|设备不限|取消设备要求",text): set_value("equipment",[])
    if re.search(r"钢琴|视频会议|摄像头|噪音|安静|靠窗|无障碍|空调|饮水|实时空闲插座",text):
        if re.search(r"不需要|取消.*要求",text):
            set_value("equipment",equipment)
        else:
            issues["unsupported"] = {"status":"有歧义","reason":"当前数据无法核验所提到的额外设备或安静要求。请调整要求或明确取消该要求。"}

    if "插座" in text or (state.get("unresolved",{}).get("socket_type") and re.search(r"国标|英标|港标",text)):
        if re.search(r"(?:取消|不要|不需要|去掉).*插座|插座不限",text):
            for key in ("socket_type","socket_min","socket_mode"): set_value(key,None)
        else:
            plug = "CN" if "国标" in text else "HK" if re.search(r"英标|港标",text) else current.get("socket_type") or "any"
            set_value("socket_type",plug)
            count = re.search(rf"({NUM})\s*个(?:可用)?(?:国标|英标|港标)?插座",text)
            if count: set_value("socket_min",number(count[1]))
            if kind == "booking":
                set_value("socket_mode", "preferred" if re.search(r"优先|最好|尽量|偏好",text) else "required")
                if re.search(r"当前可用|空闲插座|保证.*插座",text):
                    issues["socket_live"] = {"status":"有歧义","reason":"没有实时插座占用数据，不能保证空闲数量。请改为房间设施偏好或取消此要求。"}
    if re.search(r"改为偏好|改成偏好|只作偏好", text) and current.get("socket_type"):
        set_value("socket_mode","preferred")
    if re.search(r"可以走楼梯|可以爬楼|不必只.*电梯|不用只.*电梯|取消电梯限制",text):
        set_value("lift_only",False)
    elif re.search(r"只坐电梯|只乘电梯|不能爬楼|不爬楼",text):
        set_value("lift_only",True)
    limit = re.search(rf"(?:通勤|步行|走路|路程).{{0,8}}?({NUM})\s*分钟",text)
    if limit:
        set_value("travel_max",number(limit[1]))
        if re.search(r"步行|走路",limit.group()):
            issues["travel_scope"] = {"status":"有歧义","reason":"这个上限是否包含等电梯和跨楼时间？", "choices":["包含等电梯","取消通勤上限"]}
    if "最近" in text or "通勤最短" in text: set_value("travel_priority",True)
    if re.search(r"取消通勤上限|通勤不限",text): set_value("travel_max",None)
    if re.search(r"接受分段|可以换教室|可以分段|允许分段|接受换房",text): set_value("allow_split",True)
    if re.search(r"不要分段|不换教室|取消分段",text): set_value("allow_split",False)

    for key, item in changes.items():
        if item.get("model_suggestion") and key not in issues:
            issues[key] = {"status":"有歧义", "reason":f"模型把“{item['source']}”理解为{LABELS[key]}={item['value']}，请在清单中核对后应用。"}
    return changes, issues
