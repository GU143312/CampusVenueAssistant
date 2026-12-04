"""Persistent, versioned domain workflow shared by independent framework adapters."""
import copy
import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import campus_dataset
from availability import search
from booking_rules import reserve, cancel_plan, BookingConflictError
from hybrid_contract import empty_state, values, checklist, validate_value, LABELS, QUESTIONS
from hybrid_parser import intent, extract
from hybrid_rules import validate_requirements, socket_evidence, travel_details, qualify
from room_schedule import room_schedule
import preference_memory
from rule_retrieval import clarification_citations, excerpts, retrieve


class StaleVersion(ValueError):
    pass


class HybridService:
    def __init__(self, path, route, clock=time.time):
        self.path, self.route, self.clock = Path(path).resolve(), route, clock
        self.rule_mode = os.getenv("CAMPUS_RULE_RETRIEVAL", "off").lower()
        self.memory_enabled = os.getenv("CAMPUS_PREFERENCE_MEMORY", "0") == "1"

    @contextmanager
    def transaction(self):
        con = sqlite3.connect(self.path.as_uri()+"?mode=rw",uri=True,timeout=15)
        con.row_factory = sqlite3.Row
        try:
            with con:
                con.execute("PRAGMA foreign_keys=ON")
                con.execute("BEGIN IMMEDIATE")
                con.execute("""CREATE TABLE IF NOT EXISTS hybrid_sessions(
                    route TEXT, session_id TEXT, user_id TEXT, body TEXT NOT NULL,
                    PRIMARY KEY(route,session_id,user_id))""")
                con.execute("""CREATE TABLE IF NOT EXISTS hybrid_actions(
                    action_id TEXT PRIMARY KEY, route TEXT, session_id TEXT, user_id TEXT,
                    version INTEGER, kind TEXT, status TEXT, expires REAL, payload TEXT, result TEXT)""")
                yield con
        finally:
            con.close()

    def _load(self, con, session_id, user_id):
        row = con.execute("SELECT body FROM hybrid_sessions WHERE route=? AND session_id=? AND user_id=?",
                          (self.route,session_id,user_id)).fetchone()
        return json.loads(row[0]) if row else empty_state()

    def _save(self, con, session_id, user_id, state):
        con.execute("INSERT INTO hybrid_sessions VALUES(?,?,?,?) ON CONFLICT(route,session_id,user_id) DO UPDATE SET body=excluded.body",
                    (self.route,session_id,user_id,json.dumps(state,ensure_ascii=False)))

    def _invalidate(self, con, session_id, user_id):
        con.execute("UPDATE hybrid_actions SET status='SUPERSEDED' WHERE route=? AND session_id=? AND user_id=? AND status='PENDING'",
                    (self.route,session_id,user_id))

    def _action(self, con, session_id, user_id, state, kind, payload):
        self._invalidate(con,session_id,user_id)
        key = "HYB-"+uuid.uuid4().hex
        expires = self.clock()+1200
        con.execute("INSERT INTO hybrid_actions VALUES(?,?,?,?,?,?,'PENDING',?,?,NULL)",
                    (key,self.route,session_id,user_id,state["version"],kind,expires,json.dumps(payload)))
        return {"action_id":key,"kind":kind,"version":state["version"],"expires_at":expires}

    def _bookings(self, con, user_id):
        return [dict(r) for r in con.execute("SELECT * FROM bookings WHERE user_id=? AND status='CONFIRMED' ORDER BY start_at,booking_id",(user_id,))]

    def _view(self, con, session_id, user_id, state, message=None):
        last = copy.deepcopy(state.get("last_response") or {})
        action = last.get("action")
        if action:
            row = con.execute("SELECT status,expires FROM hybrid_actions WHERE action_id=?",(action["action_id"],)).fetchone()
            if not row or row["status"] != "PENDING" or row["expires"] <= self.clock():
                last["action"] = None
                if row and row["status"] == "PENDING":
                    last["message"] = "上次确认已过期，请重新查询。"
        return {**last,"version":state["version"],"checklist":checklist(state),"fields":values(state),
            "history":state["history"],"bookings":self._bookings(con,user_id),
            "clock":campus_dataset.scenario_now().isoformat(),"route":self.route,
            "pending_info":bool((state.get("info") or {}).get("pending")),
            **({"message":message} if message else {})}

    def snapshot(self, session_id, user_id):
        with self.transaction() as con:
            state = self._load(con,session_id,user_id)
            # A restored session does not execute queries or writes on behalf of the user.
            validate_requirements(state,campus_dataset.scenario_now())
            return self._view(con,session_id,user_id,state)

    def _merge(self, state, changes, issues, text):
        for key,item in changes.items():
            state["fields"][key] = item
            state["unresolved"].pop(key,None)
        state["unresolved"].update(issues)
        if changes and "interpretation" not in issues:
            state["unresolved"].pop("interpretation",None)
        if "包含等电梯" in text or "取消通勤上限" in text:
            state["unresolved"].pop("travel_scope",None)
        if "socket_mode" in changes and changes["socket_mode"]["value"] in (None,"preferred"):
            state["unresolved"].pop("socket_live",None)
        if "取消" in text and any(word in text for word in ("额外要求","安静","钢琴","摄像头","靠窗","无障碍","空调","饮水","噪音","视频会议")):
            state["unresolved"].pop("unsupported",None)
        # Recalculate an implied end when its inputs change; never replace an explicit end.
        old_end = state["fields"].get("end",{})
        if any(k in changes or k in issues for k in ("start","duration","flexible")) and old_end.get("derived"):
            state["fields"].pop("end",None)
        req = values(state)
        if req.get("start") and req.get("duration") and not req.get("end") and not req["flexible"] and "start" not in state["unresolved"]:
            finish = datetime.fromisoformat("2000-01-01T"+req["start"])+timedelta(minutes=req["duration"])
            # Validation needs to see the overflow, not a wrapped clock.
            if finish.date().isoformat() == "2000-01-01":
                state["fields"]["end"] = {"value":finish.strftime("%H:%M"),"source":"开始时刻＋使用时长换算","evidence":"已知","derived":True}
        if req.get("start") and req.get("end") and not req.get("duration") and req["duration_mode"] == "window":
            start,end = (datetime.fromisoformat("2000-01-01T"+req[k]) for k in ("start","end"))
            minutes = int((end-start).total_seconds()/60)
            if minutes > 0:
                state["fields"]["duration"] = {"value":minutes,"source":"时间窗长度换算（含转场）","evidence":"已知","derived":True}

    def turn(self, session_id, user_id, message, version, request_id, proposal=None, extraction_error=False):
        return self._process(session_id,user_id,message,version,request_id,proposal=proposal,extraction_error=extraction_error)

    def begin_extraction(self, session_id, user_id, message, version, request_id):
        """Revoke pending authority BEFORE awaiting an external model, including across tabs."""
        fingerprint=hashlib.sha256(json.dumps([message,None],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        with self.transaction() as con:
            state=self._load(con,session_id,user_id)
            cached=next((r for r in state["requests"] if r[0]==request_id),None)
            if cached:
                if cached[1]!=fingerprint: raise ValueError("消息编号已用于其他内容")
                return {**self._view(con,session_id,user_id,state),"already_processed":True}
            pending=state.get("pending_extraction")
            if pending and pending["request_id"]==request_id:
                if pending["fingerprint"]!=fingerprint: raise ValueError("消息编号已用于其他内容")
                return self._view(con,session_id,user_id,state)
            if version!=state["version"]: raise StaleVersion("需求已更新，请刷新后重试")
            state["version"]+=1
            self._invalidate(con,session_id,user_id)
            state["pending_extraction"]={"request_id":request_id,"fingerprint":fingerprint}
            state["unresolved"]["interpretation"]={"status":"有歧义","reason":"新输入正在理解中，旧确认已失效。若中断，请重新描述或编辑需求。"}
            state["last_response"]={"kind":"pending","message":"正在理解新输入，旧确认已失效。","action":None,"candidates":[]}
            self._save(con,session_id,user_id,state)
            return self._view(con,session_id,user_id,state)

    def edit(self, session_id, user_id, field, value, version, request_id):
        if field not in LABELS:
            raise ValueError("未知需求字段")
        try:
            parsed = json.loads(value)
        except (ValueError,TypeError):
            parsed = value
        if parsed == "": parsed = None
        try:
            parsed = validate_value(field,parsed)
            edit = {field:{"value":parsed,"source":"用户在需求清单中修改","evidence":"已知"}}
            issue = {}
        except (ValueError,TypeError):
            edit,issue = {},{field:{"status":"不符合规则","reason":"修改未通过校验，请核对格式与支持范围。"}}
        return self._process(session_id,user_id,"修改"+LABELS[field],version,request_id,edit=(edit,issue))

    def _process(self, session_id, user_id, message, version, request_id, proposal=None, extraction_error=False, edit=None):
        fingerprint = hashlib.sha256(json.dumps([message,edit],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        with self.transaction() as con:
            state = self._load(con,session_id,user_id)
            old = next((r for r in state["requests"] if r[0]==request_id),None)
            if old:
                if old[1] != fingerprint: raise ValueError("消息编号已用于其他内容")
                return self._view(con,session_id,user_id,state,"该消息已处理；显示当前状态，未重复执行。")
            if version != state["version"]:
                raise StaleVersion("需求已在其他操作中更新，请刷新后重试。")
            kind = "booking" if edit is not None else intent(message,state)
            if kind == "experiment":
                return self._experiment(con, session_id, user_id, state, message, request_id, fingerprint)
            state.pop("pending_extraction",None)
            state["history"].append({"role":"user","content":message})
            if kind in ("sockets","travel","schedule") and not extraction_error:
                result = self._information(con,state,kind,message)
            elif kind == "list":
                result = {"kind":"list","message":"下面是当前用户的有效预约。","candidates":[],"action":None}
            elif kind == "help":
                result = {"kind":"help","message":"可以描述预约需求，或直接问插座、通勤、课表。需求明确后仍需独立确认预约。","action":None,"candidates":[]}
                if self.rule_mode in ("keyword", "tfidf"):
                    result["message"] += " 输入「/规则 自习冲突」可查阅相关条款与出处。"
                if self.memory_enabled:
                    result["message"] += " " + preference_memory.HELP
            elif message.strip() in ("好的","好","确认","确认预约","是的") and edit is None:
                result = copy.deepcopy(state.get("last_response") or {})
                result["message"] = "文字回复不会执行预约；请核对候选卡后点击明确的确认按钮。"
            else:
                state["version"] += 1
                self._invalidate(con,session_id,user_id)
                if state.get("info"):
                    state["info"]["pending"] = False
                if kind == "cancel":
                    result = self._prepare_cancel(con,state,session_id,user_id,message)
                else:
                    if extraction_error:
                        changes,issues = {},{"interpretation":{"status":"有歧义","reason":"模型提取失败，旧方案已失效。请重试或逐项编辑需求；没有创建预约。"}}
                    elif edit is not None:
                        changes,issues = edit
                    elif kind == "apply_info":
                        info = state.get("info") or {}
                        source = info.get("state",{}).get("fields",{})
                        changes = {k:v for k,v in source.items() if k in ("origin","departure","lift_only","room","date")}
                        if "destination" in source:
                            dest=source["destination"]["value"]
                            if len(dest)==4 and dest[0] in "BCON": changes["room"]={**source["destination"],"value":dest}
                        issues = {} if changes else {"interpretation":{"status":"有歧义","reason":"没有可应用的信息查询条件，请明确预约需求。"}}
                    else:
                        changes,issues = extract(message,state,campus_dataset.scenario_now(),proposal=proposal)
                        if not changes and not issues and not any(w in message for w in ("重新查询","重查","继续查询","再查","包含等电梯","取消额外要求")):
                            issues["interpretation"]={"status":"有歧义","reason":"这次输入尚无法可靠转换成需求。请具体说明要改哪项，或使用清单编辑。"}
                    self._merge(state,changes,issues,message)
                    req,issues = validate_requirements(state,campus_dataset.scenario_now())
                    if issues:
                        keys = sorted(issues,key=lambda k: (issues[k]["status"]!="有歧义", list(LABELS).index(k) if k in LABELS else -1))[:2]
                        result = {"kind":"clarify","message":" ".join(issues[k]["reason"] for k in keys),
                            "questions":[{"field":k, **issues[k]} for k in keys],"candidates":[],"action":None}
                        hits = clarification_citations(result["questions"], self.rule_mode)
                        if hits:
                            result.update(clauses=hits, retrieval_mode=self.rule_mode)
                            result["message"] += "\n相关条款：" + excerpts(hits)
                    else:
                        try:
                            result = self._search(con,state,session_id,user_id,req)
                        except (sqlite3.Error,TimeoutError,ValueError,KeyError):
                            result = {"kind":"error","message":"查询未完成，旧确认已失效。请重试；这不表示没有空位，也没有创建预约。","action":None,"candidates":[]}
                state["last_kind"] = "booking"
            state["history"].append({"role":"assistant","content":result["message"]})
            state["history"] = state["history"][-60:]
            state["last_response"] = result
            state["requests"] = (state["requests"]+[[request_id,fingerprint]])[-100:]
            self._save(con,session_id,user_id,state)
            return self._view(con,session_id,user_id,state)

    def _experiment(self, con, session_id, user_id, state, message, request_id, fingerprint):
        command, *args = message.split()
        if command == "/规则":
            if self.rule_mode not in ("keyword", "tfidf"):
                reply = {"message": "规则检索未开启。"}
            elif not args:
                reply = {"message": "请输入检索问题，例如「/规则 自习冲突」。"}
            else:
                hits = retrieve(" ".join(args), self.rule_mode)
                reply = {"retrieval_mode": self.rule_mode, "clauses": hits,
                         "message": excerpts(hits) or "没有匹配的条款。预约时仍会核验全部规则。"}
        elif self.memory_enabled:
            reply = preference_memory.manage(con, self.route, user_id, command, args)
        else:
            reply = {"message": "跨对话偏好未开启。"}

        history = (state["history"] + [{"role": "user", "content": message},
                                       {"role": "assistant", "content": reply["message"]}])[-60:]
        # Show profile controls transiently. Clear can remove the only stored profile values.
        # Keep the booking response, pending information/extraction and confirmation intact.
        if command == "/规则":
            state["history"] = history
        state["requests"] = (state["requests"] + [[request_id, fingerprint]])[-100:]
        self._save(con, session_id, user_id, state)
        return {"kind": "experiment", "action": None, "candidates": [], **self._view(con, session_id, user_id, state),
                "history": history, **reply}

    def _information(self, con, state, kind, message):
        existing = state.get("info") or {}
        info_state = copy.deepcopy(existing["state"]) if existing.get("kind")==kind and existing.get("pending") else empty_state()
        changes,issues = extract(message,info_state,campus_dataset.scenario_now(),kind=kind)
        self._merge(info_state,changes,issues,message)
        req = values(info_state)
        required = {"sockets":["room"],"travel":["origin","destination","departure"],"schedule":["room","date"]}[kind]
        pending = dict(info_state["unresolved"])
        for key in required:
            if not req.get(key): pending.setdefault(key,{"status":"待补充","reason":QUESTIONS[key]})
        result = {"kind":kind,"action":None,"candidates":[],"information":None}
        if pending:
            result.update(message=" ".join(v["reason"] for v in list(pending.values())[:2]),
                questions=[{"field":k,**v} for k,v in list(pending.items())[:2]])
        elif kind == "sockets":
            row = con.execute("SELECT * FROM rooms WHERE room_id=?",(req["room"],)).fetchone()
            if row:
                evidence = socket_evidence(dict(row),{})
                result.update(message=f"{req['room']}：{evidence['type_label']}，数量原始记录为“{evidence['count_raw']}”。{evidence['notice']}",information={"room_id":req["room"],**evidence})
            else: result["message"]="未找到这个房间，请核对房号。"
        elif kind == "travel":
            day = req.get("date") or campus_dataset.scenario_now().date().isoformat()
            departure = datetime.fromisoformat(day+"T"+req["departure"])
            details = travel_details(req["origin"],req["destination"],departure,req["lift_only"])
            result.update(message=f"按{departure.isoformat()}出发估算，约{details['minutes']}分钟，预计{details['arrival']}抵达。采用模拟路线与等待时间。",information=details)
        else:
            code,data = room_schedule(con,req["room"],req["date"],campus_dataset.scenario_now())
            result.update(message="已查询该房间整日课表；占用条目不包含个人身份。" if code=="OK" else f"课表查询未成功：{code}",information=data)
        state["info"]={"kind":kind,"state":info_state,"pending":bool(pending)}
        return result

    def _search(self, con, state, session_id, user_id, req):
        first = datetime.fromisoformat(req["date"]+"T"+req["start"])
        last = datetime.fromisoformat(req["date"]+"T"+req["end"])
        evidence_failures=[]
        def static_filter(room):
            evidence=socket_evidence(room,req)
            if req.get("socket_mode")=="required" and evidence["verdict"]!="met":
                evidence_failures.append({"room_id":room["room_id"],**evidence})
                return False
            return True
        candidates,_ = search(con,first=first,last=last,minutes=req["duration"],people=req["people"],purpose=req["purpose"],
            now=campus_dataset.scenario_now().replace(tzinfo=None),equipment=req["equipment"],building=req.get("building"),
            room_id=req.get("room"),flexible=req["flexible"],lift_only=req["lift_only"],room_filter=static_filter,
            duration_mode=req["duration_mode"],allow_split=req["allow_split"],
            candidate_filter=lambda candidate: not qualify(con,candidate,req)["problems"])
        qualified=[]
        for candidate in candidates:
            detail=qualify(con,candidate,req)
            if any(not p.startswith("净用房仅") for p in detail["problems"]): continue
            candidate={**candidate,**detail,"bookable":not detail["problems"]}
            signature=[(l["room_id"],l["start_at"],l["end_at"]) for l in candidate["legs"]]
            candidate["candidate_id"]=hashlib.sha256(json.dumps([signature,req],sort_keys=True).encode()).hexdigest()[:24]
            qualified.append(candidate)
        remembered = (preference_memory.active(preference_memory.read(con, self.route, user_id), state["fields"])
                      if self.memory_enabled else {})
        def ranking(c):
            socket_score=sum(e["verdict"]=="met" for e in c["sockets"]) if req.get("socket_mode")=="preferred" else 0
            # Qualitative abundance is only a preference, never evidence of a minimum count.
            def abundance(e):
                raw=e["count_raw"].lower()
                if e["type"] == "None": return (0,0)
                if "many" in raw or "per seat" in raw: return (3,0)
                if e["exact_count"] is not None: return (2,e["exact_count"])
                if raw.startswith("about"): return (1,0)
                return (0,0)
            richness=min((abundance(e) for e in c["sockets"]),default=(0,0)) if req.get("socket_mode")=="preferred" else (0,0)
            minutes=c["approach"]["minutes"] if c["approach"] and req["travel_priority"] else 0
            return (not c["bookable"],minutes,-socket_score,-richness[0],-richness[1],-c["usable_minutes"],
                    c["building"]!=req.get("preferred_building"),preference_memory.tie_break(c, remembered),
                    c["start_at"],c["room_id"])
        qualified.sort(key=ranking)
        qualified=qualified[:6]
        message="请核对需求和候选详情，点击确认后才会预约。"
        if remembered:
            message += " 同等条件参考了已保存的偏好，可输入「/查看偏好」核对。"
        if req.get("socket_mode")=="preferred":
            message+=" 插座偏好排序参考记录丰富程度：很多／每座附近、精确数量、约数、未知；这不是实测数量比较。"
        if not qualified:
            message="没有找到满足当前可核验条件的方案，请调整需求；系统没有放宽条件。"
            if evidence_failures and any(e["verdict"]=="unknown" for e in evidence_failures):
                message="插座记录包含约数或未知，无法核验硬要求。请调整要求或明确改为偏好；未将未知当成满足。"
        elif not any(c["bookable"] for c in qualified):
            message="下列方案净用房时长不足，不能直接确认。请明确修改时长、时间窗或分段要求后重查。"
        result={"kind":"candidates","message":message,"candidates":qualified,"action":None,"socket_evidence":evidence_failures[:16]}
        if any(c["bookable"] for c in qualified):
            result["action"]=self._action(con,session_id,user_id,state,"book",{"requirements":req,"candidates":qualified})
        return result

    def _prepare_cancel(self, con, state, session_id, user_id, message):
        import re
        match=re.search(r"BK-[A-Z0-9]+",message.upper())
        if not match: return {"kind":"clarify","message":"请从我的预约选择要取消的方案，或给出预约编号。","action":None,"candidates":[]}
        row=con.execute("SELECT * FROM bookings WHERE booking_id=? AND user_id=? AND status='CONFIRMED'",(match.group(),user_id)).fetchone()
        if not row: return {"kind":"blocked","message":"没有找到属于当前用户的有效预约。","action":None,"candidates":[]}
        rows=[dict(r) for r in con.execute("SELECT * FROM bookings WHERE plan_id=? AND user_id=? ORDER BY start_at",(row["plan_id"],user_id))]
        return {"kind":"cancel","message":"将取消下面完整方案的全部分段，尚未执行。","cancel_preview":rows,"candidates":[],
            "action":self._action(con,session_id,user_id,state,"cancel",{"booking_id":match.group()})}

    def confirm(self, session_id, user_id, action_id, version, candidate_id=None):
        with self.transaction() as con:
            state=self._load(con,session_id,user_id)
            row=con.execute("SELECT * FROM hybrid_actions WHERE action_id=? AND route=? AND session_id=? AND user_id=?",(action_id,self.route,session_id,user_id)).fetchone()
            if not row: raise PermissionError("确认操作不属于当前用户与会话")
            payload=json.loads(row["payload"])
            if row["status"]=="CONFIRMED":
                result=json.loads(row["result"])
                if result["candidate_id"]!=candidate_id: raise ValueError("已确认操作不能更换方案")
                return self._view(con,session_id,user_id,state,"该操作已完成，未重复写入。请查看当前有效预约。")
            if version!=state["version"] or version!=row["version"]: raise StaleVersion("需求已变化，请重查并再次确认")
            if row["status"]!="PENDING": raise ValueError("旧确认操作已失效")
            if row["expires"]<=self.clock():
                con.execute("UPDATE hybrid_actions SET status='EXPIRED' WHERE action_id=?",(action_id,))
                state["last_response"]={"kind":"expired","message":"确认已过期，请重新查询。","action":None,"candidates":[]}
                self._save(con,session_id,user_id,state)
                return self._view(con,session_id,user_id,state)
            if row["kind"]=="cancel":
                if candidate_id is not None: raise ValueError("取消操作不接受预约候选")
                rows=cancel_plan(con,payload["booking_id"],user_id)
                result={"kind":"succeeded","message":"已取消完整方案的全部分段。","action":None,"candidates":[]}
            else:
                candidate=next((c for c in payload["candidates"] if c["candidate_id"]==candidate_id and c["bookable"]),None)
                if candidate is None: raise ValueError("所选方案不属于当前可确认候选")
                req=payload["requirements"]
                con.execute("SAVEPOINT booking")
                try:
                    detail=qualify(con,candidate,req)
                    if detail["problems"]: raise BookingConflictError("条件已变化")
                    rows,_=reserve(self.path,user_id,candidate["legs"],req["purpose"],req["people"],action_id,
                        campus_dataset.scenario_now(),equipment=req["equipment"],connection=con,lift_only=req["lift_only"])
                except (BookingConflictError,ValueError):
                    con.execute("ROLLBACK TO booking")
                    con.execute("RELEASE booking")
                    con.execute("UPDATE hybrid_actions SET status='CONFLICT' WHERE action_id=?",(action_id,))
                    result=self._search(con,state,session_id,user_id,req)
                    result["message"]="原方案已变化，已重新查询；替代方案仍需再次确认。 "+result["message"]
                    state["last_response"]=result
                    self._save(con,session_id,user_id,state)
                    return self._view(con,session_id,user_id,state)
                con.execute("RELEASE booking")
                result={"kind":"succeeded","message":"预约成功："+"、".join(r["booking_id"] for r in rows),"action":None,"candidates":[]}
            con.execute("UPDATE hybrid_actions SET status='CONFIRMED',result=? WHERE action_id=?",(json.dumps({"candidate_id":candidate_id}),action_id))
            state["last_response"]=result
            state["history"].append({"role":"assistant","content":result["message"]})
            self._save(con,session_id,user_id,state)
            return self._view(con,session_id,user_id,state)
