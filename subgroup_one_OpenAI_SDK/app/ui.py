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


async def query_rooms(day, start, end, duration, participants, equipment, required, preferred, purpose="discussion", room_id=None,origin=None,lift_only=False,flexible_time=True):
    try:
        if any(isinstance(n, bool) or not isinstance(n, (int,float)) or not float(n).is_integer() for n in (duration,participants)):
            raise ValueError("Integer fields required")
        request = SearchRequest(date_local=day, earliest_start=start, latest_end=end,
            duration_minutes=int(duration), participants=int(participants), required_equipment=equipment,
            purpose=purpose,origin=(origin or "").strip().upper() or None,lift_only=lift_only,flexible_time=flexible_time,room_id=(room_id or "").strip().upper() or None,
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


def candidate_view(receipt):
    candidates = (receipt.get("data") or {}).get("candidates", [])
    rows = [[c["room_id"], c["building"], c["capacity"], c["start_local"][:16].replace("T", " "),
             c["end_local"][:16].replace("T", " "), ", ".join(EQUIPMENT_LABELS[e] for e in c["equipment"]),
             c["remaining_seats"], f"{c['socket_type']} / {c['socket_count']}", c["travel_minutes"],
             " → ".join(f"{l['room_id']} {l['start_at'][11:16]}–{l['end_at'][11:16]}" for l in c["legs"])
             + f"（实用 {c['usable_minutes']} 分钟）"] for c in candidates]
    choices = [(f"{i+1}. {row[-1]}", c["candidate_id"]) for i, (row, c) in enumerate(zip(rows, candidates))]
    return rows, gr.update(choices=choices, value=choices[0][1] if choices else None)


async def safe_tool(name, arguments):
    try:
        async with asyncio.timeout(25):
            return await call_tool(name, arguments)
    except Exception:
        return {"ok": False, "code": "TOOL_UNAVAILABLE", "data": None,
                "error": {"message": "连接中断，执行结果暂时未知。请刷新预约或重试同一操作；不要据此认为没有写入。"}}


async def invalidate_form(session, user):
    await safe_tool("invalidate_actions", dict(session_id=session, user_id=user))
    return None, None, "条件已改变，请重新查询；旧确认已失效。", gr.update(choices=[], value=None)


async def search_form(session, user, *args):
    await safe_tool("invalidate_actions", dict(session_id=session, user_id=user))
    status, _, receipt = await query_rooms(*args)
    if receipt.get("ok"):
        receipt = await safe_tool("prepare_booking", dict(request=receipt["data"]["searched_scope"], session_id=session, user_id=user))
        status = ("请核对所选方案（包括全部分段）后确认；查询不会预约。" if (receipt.get("data") or {}).get("candidates")
                  else "没有满足条件的方案，请调整需求后重查。") if receipt["ok"] else receipt["error"]["message"]
    rows, selection = candidate_view(receipt)
    return status, rows, receipt, selection, receipt, None


async def confirm_form(state, candidate_id, user, session):
    action = ((state or {}).get("data") or {}).get("pending_action")
    if not action:
        return "请先查询并选择方案。", [], gr.update(choices=[], value=None), state
    result = await safe_tool("confirm_booking", dict(action_id=action["action_id"], session_id=session,
                                                    user_id=user, candidate_id=candidate_id))
    if result["code"] == "CONFLICT":
        recovery = result["data"]["recovery"]
        rows, selection = candidate_view(recovery)
        return result["error"]["message"], rows, selection, recovery
    rows, selection = candidate_view(state)
    if result["ok"]:
        bookings = result["data"]["bookings"]
        message = "操作回执：" + "; ".join(f"{r['booking_id']} {r['status']}" for r in bookings)
        if result["data"]["replayed"]:
            message += "（重复确认，未重复写入）"
    else:
        message = result["error"]["message"]
    return message, rows, selection, state


async def refresh_bookings(user):
    result = await safe_tool("list_user_bookings", dict(user_id=user))
    if not result["ok"]:
        return gr.skip(), gr.skip(), result["error"]["message"]
    rows = (result.get("data") or {}).get("bookings", [])
    choices = [(f"{r['booking_id']} · {r['room_id']} · {r['start_at']} · {r['seats']}人", r["booking_id"]) for r in rows]
    return rows, gr.update(choices=choices, value=choices[0][1] if choices else None), f"当前有 {len(rows)} 条有效预约分段。"


async def prepare_cancel_form(booking_id, session, user):
    result = await safe_tool("prepare_cancel", dict(booking_id=booking_id or "", session_id=session, user_id=user))
    data = result.get("data") or {}
    message = data.get("notice") if result["ok"] else result["error"]["message"]
    return message, data.get("bookings", []), data.get("pending_action"), None


async def confirm_cancel_form(action, session, user):
    if not action:
        return "请先选择预约并查看取消预览。"
    result = await safe_tool("confirm_booking", dict(action_id=action["action_id"], session_id=session, user_id=user))
    return ("已取消整个方案的全部分段。" if result["ok"] else result["error"]["message"])


def build_ui():
    now = now_local()
    with gr.Blocks(title="Campus Venue Assistant") as demo:
        gr.Markdown("# 校园场地预约助手\nBSAI408 · OpenAI Agents SDK + MCP")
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
                purpose = gr.Radio([("小组讨论（独占）","discussion"),("自习（拼用）","study")],value=None,label="用途（必选）")
                room = gr.Textbox(label="指定教室（可选，留空表示不限）",value="")
                origin = gr.Textbox(label="出发位置（可填最近楼栋 B/C/O/N、房号或 LIB3）")
                lift = gr.Checkbox(label="只乘电梯",value=False)
                flexible = gr.Checkbox(label="允许在时间窗内调整开始时间",value=True)
                submit = gr.Button("查询可用场地", variant="primary")
            with gr.Column(scale=2):
                status = gr.Textbox(label="查询状态",interactive=False)
                table = gr.Dataframe(headers=HEADERS,interactive=False,label="候选房间时段")
                with gr.Accordion("MCP 真实返回与筛选依据",open=False):
                    receipt = gr.JSON()
        selection = gr.Dropdown(choices=[],label="选择预约方案")
        state = gr.State()
        cancel_state = gr.State()
        session = gr.State(value=lambda: uuid.uuid4().hex)
        user = gr.State(value=lambda: "sdk-"+uuid.uuid4().hex)
        confirm = gr.Button("接受所选方案并确认预约")
        inputs = [day,start,end,duration,participants,equipment,required,preferred,purpose,room,origin,lift,flexible]
        example = gr.Button("填入共同示例：12月7日 B101 2人自习半小时")
        example.click(lambda: ("2026-12-07", "18:30", "19:00", 30, 2, [], "不限", "无偏好", "study", "B101", "", False, True),
                      [], inputs).then(invalidate_form,[session,user],[state,cancel_state,status,selection])
        submit.click(search_form,[session,user,*inputs], [status,table,receipt,selection,state,cancel_state])
        for field in inputs:
            field.input(invalidate_form,[session,user],[state,cancel_state,status,selection])
        with gr.Accordion("我的预约与取消", open=True):
            gr.Markdown("当前页面使用独立演示身份；关闭页面后不会自动恢复身份。取消一个分段将取消所属方案的全部分段。")
            refresh = gr.Button("刷新我的有效预约")
            bookings_status = gr.Textbox(label="预约列表状态",interactive=False)
            bookings = gr.JSON(label="有效预约（含方案编号与分段）")
            cancel_choice = gr.Dropdown(choices=[], label="选择要取消的预约")
            preview_cancel = gr.Button("查看取消预览（尚不执行）")
            cancel_preview = gr.JSON(label="将取消的全部分段")
            cancel_status = gr.Textbox(label="取消状态",interactive=False)
            cancel_button = gr.Button("确认取消上述完整方案",variant="stop")
            refresh.click(refresh_bookings,[user],[bookings,cancel_choice,bookings_status])
            preview_cancel.click(prepare_cancel_form,[cancel_choice,session,user],[cancel_status,cancel_preview,cancel_state,state])
            cancel_choice.input(lambda: (None, [], "选择已改变，请重新查看取消预览。"), [], [cancel_state,cancel_preview,cancel_status])
            cancel_button.click(confirm_cancel_form,[cancel_state,session,user],[cancel_status]).then(
                refresh_bookings,[user],[bookings,cancel_choice,bookings_status])
        confirm.click(confirm_form,[state,selection,user,session],[status,table,selection,state]).then(
            refresh_bookings,[user],[bookings,cancel_choice,bookings_status])
        with gr.Accordion("单间教室整日课表", open=False):
            schedule_day = gr.Textbox(label="课表日期",value=now.date().isoformat())
            schedule_room = gr.Textbox(label="房间号",value="C508")
            schedule_button = gr.Button("查看整日课表与占用原因")
            schedule_result = gr.JSON(label="教学、清洁与预约占用（不含个人信息）")
            async def show_schedule(room_id, date_local):
                return await safe_tool("get_room_schedule", dict(room_id=room_id.strip().upper(),date_local=date_local))
            schedule_button.click(show_schedule,[schedule_room,schedule_day],[schedule_result])
        with gr.Accordion("模拟规则检索（关键词基线）",open=False):
            policy_query = gr.Textbox(value="时长和投影设备要求",label="规则问题")
            policy_button = gr.Button("检索条款")
            policy_result = gr.JSON()
            policy_button.click(query_policy,[policy_query],[policy_result])

    return demo


if __name__ == "__main__":
    build_ui().launch(server_name="127.0.0.1", share=False, inbrowser=False)
