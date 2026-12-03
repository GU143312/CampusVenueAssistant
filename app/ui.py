import asyncio
import os
from datetime import timedelta

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
import gradio as gr
from pydantic import ValidationError

from app.mcp_client import call_tool
from domain.query_service import now_local
from domain.schemas import SearchRequest

HEADERS = ["Room", "Building", "Capacity", "Start UTC+08", "End UTC+08", "Equipment", "Preference met"]
EQUIPMENT_LABELS = {"projector":"Projector", "whiteboard":"Whiteboard", "video_conference":"Video conferencing"}


async def query_rooms(day, start, end, duration, participants, equipment, required, preferred):
    try:
        if any(isinstance(n, bool) or not isinstance(n, (int,float)) or not float(n).is_integer() for n in (duration,participants)):
            raise ValueError("Integer fields required")
        request = SearchRequest(date_local=day, earliest_start=start, latest_end=end,
            duration_minutes=int(duration), participants=int(participants), required_equipment=equipment,
            # Accept previous labels for existing clients while displaying English.
            required_building=None if required in ("Any building", "不限") else required,
            preferred_building=None if preferred in ("No preference", "无偏好") else preferred)
        async with asyncio.timeout(25):
            receipt = await call_tool("search_available_rooms", {"request": request.model_dump(mode="json")})
        if not receipt["ok"]:
            return f"Query failed - {receipt['code']}: {receipt['error']['message']}", [], receipt
        data = receipt["data"]
        rows = [[c["room_id"], c["building"], c["capacity"], c["start_local"][:16].replace("T"," "), c["end_local"][:16].replace("T"," "),
                 ", ".join(EQUIPMENT_LABELS[e] for e in c["equipment"]), "Yes" if c["preferred_building_match"] else "No"] for c in data["candidates"]]
        status = f"Found {data['total_matches']} available room slots. Showing {len(rows)}. This query does not reserve a room." if rows else "No slots satisfy all required constraints. Adjust your requirements and search again."
        return status, rows, receipt
    except (ValidationError, ValueError):
        return "Missing or invalid input. Check the date, times, number of participants and duration.", [], {"code": "INVALID_ARGUMENT"}
    except Exception:
        return "MCP connection or query failed. Check the demo database and runtime. This does not mean that no rooms are available.", [], {"code": "TOOL_UNAVAILABLE"}


async def query_policy(query):
    try:
        async with asyncio.timeout(25):
            return await call_tool("search_policies", {"query": query, "top_k": 3})
    except Exception:
        return {"ok": False, "code": "TOOL_UNAVAILABLE"}


def build_ui():
    now = now_local()
    friday = now.date() + timedelta(days=(4 - now.weekday()) % 7)
    with gr.Blocks(title="Campus Venue Assistant") as demo:
        gr.Markdown("# Campus Venue Assistant\nBSAI408 · OpenAI Agents SDK + MCP · Proposal prototype")
        gr.Markdown(f"**Simulated data / Read-only mode / No API key required**\n\nReference time: {now.isoformat()}\n\nThis form demonstrates the SDK MCP connection and room queries. It does not call a language model.")
        with gr.Row():
            with gr.Column(scale=1):
                day = gr.Textbox(label="Date (YYYY-MM-DD)", value=friday.isoformat())
                with gr.Row():
                    start = gr.Dropdown([f"{h:02}:{m:02}" for h in range(8,22) for m in (0,30)], value="15:30", label="Earliest start")
                    end = gr.Dropdown([f"{h:02}:{m:02}" for h in range(8,22) for m in (0,30)] + ["22:00"], value="19:30", label="Latest end")
                participants = gr.Slider(1,100,value=6,step=1,label="Participants (required)")
                duration = gr.Dropdown([30,60,90,120],value=120,label="Duration (minutes)")
                equipment = gr.CheckboxGroup([(label, value) for value, label in EQUIPMENT_LABELS.items()], value=["projector"], label="Required equipment (leave empty for none)")
                required = gr.Dropdown(["Any building","B","C"],value="Any building",label="Required building (hard constraint)")
                preferred = gr.Dropdown(["No preference","B","C"],value="C",label="Preferred building (ranking only)")
                submit = gr.Button("Find available rooms", variant="primary")
            with gr.Column(scale=2):
                status = gr.Textbox(label="Query status",interactive=False)
                table = gr.Dataframe(headers=HEADERS,interactive=False,label="Available room slots")
                with gr.Accordion("MCP response and filtering details",open=False):
                    receipt = gr.JSON()
        submit.click(query_rooms, [day,start,end,duration,participants,equipment,required,preferred], [status,table,receipt])
        with gr.Accordion("Simulated policy search (keyword baseline)",open=False):
            policy_query = gr.Textbox(value="Duration and projector requirements",label="Policy question")
            policy_button = gr.Button("Search policies")
            policy_result = gr.JSON()
            policy_button.click(query_policy,[policy_query],[policy_result])
        gr.Markdown("Booking, cancellation and university system integration are not available. A separate natural-language agent entry point exists, but real-model performance has not been validated.")
    return demo


if __name__ == "__main__":
    build_ui().launch(server_name="127.0.0.1", share=False, inbrowser=False, footer_links=[])
