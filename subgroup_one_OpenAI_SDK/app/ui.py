import asyncio
import os
import uuid

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
import gradio as gr
from pydantic import ValidationError

from app.mcp_client import call_tool
from domain.query_service import now_local
from domain.schemas import SearchRequest

HEADERS = ["房间", "楼栋", "容量", "开始 UTC+08", "结束 UTC+08", "设备", "余位", "插座提示", "预计到场（分钟）","分段与净用时"]
EQUIPMENT_LABELS = {"projector":"投影", "whiteboard":"白板"}


async def query_rooms(day, start, end, duration, participants, equipment, required, preferred, purpose="discussion", room_id=None,origin=None,lift_only=False):
    try:
        if any(isinstance(n, bool) or not isinstance(n, (int,float)) or not float(n).is_integer() for n in (duration,participants)):
            raise ValueError("Integer fields required")
        request = SearchRequest(date_local=day, earliest_start=start, latest_end=end,
            duration_minutes=int(duration), participants=int(participants), required_equipment=equipment,
            purpose=purpose,origin=(origin or "").strip().upper() or None,lift_only=lift_only,room_id=(room_id or "").strip().upper() or None,
            required_building=None if required == "不限" else required,
            preferred_building=None if preferred == "无偏好" else preferred)
        async with asyncio.timeout(25):
            receipt = await call_tool("search_available_rooms", {"request": request.model_dump(mode="json")})
        if not receipt["ok"]:
            return f"查询失败 · {receipt['code']}：{receipt['error']['message']}", [], receipt
        data = receipt["data"]
        rows = [[c["room_id"], c["building"], c["capacity"], c["start_local"][:16].replace("T"," "), c["end_local"][:16].replace("T"," "),
                 ", ".join(EQUIPMENT_LABELS[e] for e in c["equipment"]), c["remaining_seats"],
                 f"{c['socket_type']} / {c['socket_count']}", c["travel_minutes"], " → ".join(f"{l['room_id']} {l['start_at'][11:16]}–{l['end_at'][11:16]}" for l in c["legs"])+f"（实用 {c['usable_minutes']} 分钟）"] for c in data["candidates"]]
        status = f"找到 {data['total_matches']} 个可用房间时段，展示 {len(rows)} 个。查询不锁定场地。" if rows else "没有满足全部硬约束的时段；请自行调整条件后重查。"
        if not rows:
            static_matches = data["excluded_rooms_by_first_reason"].get("no_free_slot",0)
            status = "没有满足全部条件的时段：符合场地条件的房间均无足够余位。" if static_matches else "没有满足场地条件的房间，换时间也无法满足相同场地要求。"
        if rows and data["candidates"][0]["match_type"] != "full":
            status = "以下方案仅满足部分时间。请核对分段、转场和净用时，再决定是否接受。"
        return status, rows, receipt
    except (ValidationError, ValueError):
        return "输入不完整或格式不正确：请检查日期、时间、人数和时长。", [], {"code": "INVALID_ARGUMENT"}
    except Exception:
        return "MCP 连接或查询失败，请检查种子数据库与运行环境；此结果不代表没有空位。", [], {"code": "TOOL_UNAVAILABLE"}


async def query_policy(query):
    try:
        async with asyncio.timeout(25):
            return await call_tool("search_policies", {"query": query, "top_k": 3})
    except Exception:
        return {"ok": False, "code": "TOOL_UNAVAILABLE"}


async def search_form(*args):
    status,rows,receipt = await query_rooms(*args)
    candidates = (receipt.get("data") or {}).get("candidates", [])
    choices = [(f"{i+1}. {row[-1]}",c["candidate_id"]) for i,(row,c) in enumerate(zip(rows,candidates))]
    return status,rows,receipt,gr.update(choices=choices,value=choices[0][1] if choices else None), (receipt,uuid.uuid4().hex)


async def confirm_form(state, candidate_id, user):
    if not state:
        return "请先查询并选择方案。"
    receipt,key = state
    data = receipt.get("data") or {}
    candidate = next((c for c in data.get("candidates",[]) if c["candidate_id"]==candidate_id),None)
    if candidate is None:
        return "请重新查询并选择方案。"
    fields = ("room_id","start_at","end_at")
    result = await call_tool("confirm_booking",dict(request=data["searched_scope"], candidate_id=candidate_id,
        user_id=user, request_id=key,legs=[{k:l[k] for k in fields} for l in candidate["legs"]]))
    return ("预约成功 " + ", ".join(r["booking_id"] for r in result["data"]["bookings"])) if result["ok"] else result["error"]["message"]


def build_ui():
    now = now_local()
    with gr.Blocks(title="Campus Venue Assistant") as demo:
        gr.Markdown("# 校园场地查询助手\nBSAI408 · OpenAI Agents SDK + MCP · Proposal 原型")
        gr.Markdown(f"**模拟数据 / 共享预约 / 无需 API Key**　时间基准：{now.isoformat()}\n\n本页通过 MCP 查询余位；选择并确认后写入预约。")
        with gr.Row():
            with gr.Column(scale=1):
                day = gr.Textbox(label="日期 YYYY-MM-DD", value=now.date().isoformat())
                with gr.Row():
                    start = gr.Dropdown([f"{h:02}:{m:02}" for h in range(8,22) for m in (0,15,30,45)], value="18:30", label="最早开始")
                    end = gr.Dropdown([f"{h:02}:{m:02}" for h in range(8,22) for m in (0,15,30,45)] + ["22:00"], value="19:00", label="最晚结束")
                participants = gr.Slider(1,100,value=2,step=1,label="人数（硬约束）")
                duration = gr.Dropdown(list(range(30,841,15)),value=30,label="时长（分钟）")
                equipment = gr.CheckboxGroup(["projector","whiteboard"], value=[], label="必需设备（不选表示无要求）")
                required = gr.Dropdown(["不限","B","C","O","N"],value="不限",label="必须楼栋（硬约束）")
                preferred = gr.Dropdown(["无偏好","B","C","O","N"],value="无偏好",label="偏好楼栋（只影响排序）")
                purpose = gr.Radio([("小组讨论（独占）","discussion"),("自习（拼用）","study")],value="study",label="用途")
                room = gr.Textbox(label="指定教室（可选）",value="B101")
                origin = gr.Textbox(label="出发位置（可填最近楼栋 B/C/O/N、房号或 LIB3）")
                lift = gr.Checkbox(label="只乘电梯",value=False)
                submit = gr.Button("查询可用场地", variant="primary")
            with gr.Column(scale=2):
                status = gr.Textbox(label="查询状态",interactive=False)
                table = gr.Dataframe(headers=HEADERS,interactive=False,label="候选房间时段")
                with gr.Accordion("MCP 真实返回与筛选依据",open=False):
                    receipt = gr.JSON()
        selection = gr.Dropdown(choices=[],label="选择预约方案")
        state = gr.State()
        user = gr.State(value=lambda: "sdk-"+uuid.uuid4().hex)
        confirm = gr.Button("接受所选方案并确认预约")
        submit.click(search_form,[day,start,end,duration,participants,equipment,required,preferred,purpose,room,origin,lift],
                     [status,table,receipt,selection,state])
        confirm.click(confirm_form,[state,selection,user],[status])
        with gr.Accordion("模拟规则检索（关键词基线）",open=False):
            policy_query = gr.Textbox(value="时长和投影设备要求",label="规则问题")
            policy_button = gr.Button("检索条款")
            policy_result = gr.JSON()
            policy_button.click(query_policy,[policy_query],[policy_result])

    return demo


if __name__ == "__main__":
    build_ui().launch(server_name="127.0.0.1", share=False, inbrowser=False)
