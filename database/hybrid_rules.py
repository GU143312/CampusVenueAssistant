"""Socket evidence and travel/itinerary checks used during search AND commit."""
from datetime import datetime, time, timedelta
import re

from booking_rules import journey, transfer_minutes
from campus_dataset import POLICY

SOCKET_LABELS = {"HK":"英标／港式", "New CN":"新国标", "Mixed":"混合类型（各类型数量未知）", "None":"无插座"}


def socket_evidence(room, request):
    raw = str(room["socket_count"])
    plug = room["socket_type"]
    exact = int(raw) if re.fullmatch(r"\d+",raw) else None
    precision = "已知" if exact is not None else "未知" if raw == "Unknown" else "估算"
    wanted, minimum = request.get("socket_type"), request.get("socket_min")
    verdict, reasons = "met", []
    if wanted:
        if plug == "None" or exact == 0:
            verdict, reasons = "unmet", ["此房间记录为无插座"]
        elif wanted != "any":
            if plug == "Mixed":
                verdict, reasons = "unknown", ["混合类型未注明各类型数量，无法核验指定类型"]
            elif plug != {"CN":"New CN", "HK":"HK"}[wanted]:
                verdict, reasons = "unmet", ["插座类型不符合要求"]
        if minimum is not None and verdict == "met":
            if exact is None:
                verdict, reasons = "unknown", [f"数量记录为“{raw}”，不能保证至少{minimum}个"]
            elif exact < minimum:
                verdict, reasons = "unmet", ["记录的插座总量不足"]
    return {"type":plug, "type_label":SOCKET_LABELS.get(plug, "未知类型"), "count_raw":raw,
            "exact_count":exact, "precision":precision, "verdict":verdict, "reasons":reasons,
            "notice":"这是房间设施记录，不代表当前空闲数量；系统不预留插座。"}


def travel_details(origin, destination, departure, lift_only=False):
    minutes = journey(origin,destination,departure,lift_only)
    minute = departure.hour*60+departure.minute
    peak = any(t-15 <= minute <= t for t in (530,540,750,930,1140)) or any(t <= minute <= t+15 for t in (700,710,920,1100,1310))
    return {"origin":origin, "destination":destination, "departure":departure.isoformat(),
        "minutes":minutes, "arrival":(departure+timedelta(minutes=minutes)).isoformat(),
        "peak":peak, "mode":"只乘电梯" if lift_only else "按楼梯与电梯估算择快",
        "assumptions":["楼栋未指定楼层时按一楼入口", "楼层按房号首位推定",
            "图书馆与教学翼按一楼转场", "采用模拟的跨楼、楼梯与电梯等待时间"], "evidence":"估算"}


def validate_requirements(state, now):
    from hybrid_contract import values
    req = values(state)
    issues = dict(state["unresolved"])
    # Recompute constraints after every correction; parser ambiguity is retained separately.
    issues = {k:v for k,v in issues.items() if not v.get("computed")}
    def issue(key, reason, status="待补充"):
        issues.setdefault(key,{"status":status,"reason":reason,"computed":True})
    for key,label in (("date","日期"),("start","开始时间"),("duration","使用时长"),("people","人数"),("purpose","用途（自习还是讨论）")):
        if req.get(key) is None:
            issue(key,"请补充"+label)
    if req.get("socket_min") is not None or req.get("socket_type"):
        if not req.get("socket_type"): issue("socket_type","插座需要哪种类型？也可以选择不限类型")
        if not req.get("socket_mode"): issue("socket_mode","插座条件是必须满足，还是优先满足？")
    if req.get("origin") or req.get("travel_max") or req.get("travel_priority") or req.get("arrival"):
        if not req.get("origin"): issue("origin","请说明出发位置")
        if not req.get("departure"): issue("departure","请说明实际出发时刻，不能用预约开始时间代替")
    if req.get("flexible") and not req.get("end"):
        issue("end","时间窗最晚几点结束？")
    if req.get("date"):
        day = datetime.fromisoformat(req["date"]).date()
        if not now.date() <= day < now.date()+timedelta(days=POLICY["rules"]["horizon_days"]):
            issue("date","日期超出演示时钟起14天范围","不符合规则")
    if req.get("start") and req.get("duration") and "start" not in issues:
        start = datetime.fromisoformat("2000-01-01T"+req["start"])
        end = datetime.fromisoformat("2000-01-01T"+req["end"]) if req.get("end") else start+timedelta(minutes=req["duration"])
        if start.time() < time(8) or end.date()!=start.date() or end.time()>time(22):
            issue("end","使用时段超出08:00—22:00；请修改时间或时长，系统不会自动缩短","不符合规则")
        elif end <= start:
            issue("end","结束必须晚于开始","不符合规则")
        elif req["duration_mode"] == "net" and (end-start).total_seconds()/60 < req["duration"]:
            issue("duration","时间窗短于要求的净使用时长","不符合规则")
        if start.minute%15 or end.minute%15:
            issue("start","预约起止时间需对齐15分钟","不符合规则")
    state["unresolved"] = issues
    return req, issues


def qualify(con, candidate, req, *, enforce_duration=True):
    """Re-read static room metadata. Seat conflicts are checked by the shared writer."""
    import json
    problems, sockets, moves = [], [], []
    legs = candidate["legs"]
    if len(legs)>2 or (len(legs)>1 and not req.get("allow_split")):
        problems.append("未同意分段或超过两间房")
    net = 0
    for i,leg in enumerate(legs):
        row = con.execute("SELECT * FROM rooms WHERE room_id=?",(leg["room_id"],)).fetchone()
        if row is None:
            problems.append("房间已不存在"); continue
        room = dict(row)
        if not room["enabled"] or room["requires_lab"] or room["capacity"] < req["people"]:
            problems.append("房间资格或容量已变化")
        if req.get("building") and room["building"] != req["building"]:
            problems.append("不符合必须楼栋")
        if req.get("room") and room["room_id"] != req["room"]:
            problems.append("不符合指定房间")
        if not set(req["equipment"]) <= set(json.loads(room["equipment"])):
            problems.append("设备条件不符合")
        evidence = socket_evidence(room,req)
        sockets.append({"room_id":room["room_id"], **evidence})
        if req.get("socket_mode") == "required" and evidence["verdict"] != "met":
            problems.extend(evidence["reasons"])
        start,end = (datetime.fromisoformat(leg[k]) for k in ("start_at","end_at"))
        first = datetime.fromisoformat(req["date"]+"T"+req["start"])
        last = datetime.fromisoformat(req["date"]+"T"+req["end"])
        if start < first or end > last or (not req["flexible"] and i==0 and start != first):
            problems.append("时段不在已确认需求范围内")
        net += int((end-start).total_seconds()/60)
        if i:
            previous = legs[i-1]
            departure = datetime.fromisoformat(previous["end_at"])
            route = travel_details(previous["room_id"],leg["room_id"],departure,req["lift_only"])
            reserved = transfer_minutes(previous["room_id"],leg["room_id"],departure,req["lift_only"])
            gap = int((start-departure).total_seconds()/60)
            route.update(reserved_minutes=reserved, gap_minutes=gap, packing_minutes=2,
                         buffer_minutes=max(0,gap-route["minutes"]-2))
            moves.append(route)
            if gap < reserved: problems.append("转场间隔不满足路线与缓冲要求")
            if req.get("travel_max") is not None and route["minutes"] > req["travel_max"]:
                problems.append("分段转场超过通勤上限")
    first_start = datetime.fromisoformat(legs[0]["start_at"])
    approach = None
    if req.get("origin"):
        departure = datetime.fromisoformat(req["date"]+"T"+req["departure"])
        approach = travel_details(req["origin"],legs[0]["room_id"],departure,req["lift_only"])
        arrival = datetime.fromisoformat(approach["arrival"])
        deadline = min(first_start,datetime.fromisoformat(req["date"]+"T"+req["arrival"])) if req.get("arrival") else first_start
        if arrival > deadline: problems.append("按实际出发时刻估算无法准时抵达")
        if req.get("travel_max") is not None and approach["minutes"] > req["travel_max"]:
            problems.append("预计通勤超过上限")
    if enforce_duration and req["duration_mode"] == "net" and net < req["duration"]:
        problems.append(f"净用房仅{net}分钟，未满足{req['duration']}分钟")
    elapsed = int((datetime.fromisoformat(legs[-1]["end_at"])-first_start).total_seconds()/60)
    if enforce_duration and req["duration_mode"] == "window" and elapsed < req["duration"]:
        problems.append(f"净用房仅{net}分钟，整体时段{elapsed}分钟短于要求的{req['duration']}分钟时间窗")
    return {"problems":list(dict.fromkeys(problems)), "sockets":sockets, "approach":approach,
            "transfers":moves, "usable_minutes":net,
            "elapsed_minutes":elapsed}
