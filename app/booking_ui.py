"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.
Local chat, evidence, exact-action preview and explicit confirmation.
"""
import os
from datetime import datetime

os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
import gradio as gr

from app.booking_controller import BookingController
from domain.booking_service import BookingError
from domain.query_service import now_local, TZ


def preview(proposal):
    if not proposal:
        return "No action awaiting confirmation."
    p = proposal["payload"]
    if proposal["kind"] == "create":
        c, r = p["candidate"], p["requirements"]
        return (f"BOOK **{c['room_id']}**, **{c['start_local']} — {c['end_local']}**\n\n"
                f"Participants: **{r['participants']}**; duration: **{r['duration_minutes']} min**; "
                f"equipment: **{r['required_equipment']}**; required building: **{r.get('required_building') or 'Any'}**.\n\n"
                f"Requirement version: **{proposal['version']}**. Nothing is booked until you confirm below.")
    b = p["booking"]
    start, end = (datetime.fromtimestamp(b[k], TZ).isoformat() for k in ("start_ts", "end_ts"))
    return f"CANCEL **{b['booking_id']}**, room **{b['room_id']}**, **{start} — {end}**. Confirm below to cancel this exact booking."


def view(controller, sid):
    state = controller.service.snapshot(sid)
    choices = [(f"{c['room_id']} | {c['start_local'][11:16]}–{c['end_local'][11:16]} | capacity {c['capacity']}", c["candidate_id"])
               for c in state["candidates"]]
    suggestions = controller.suggestions.active_for_session(sid)
    sug_choices = [
        (f"{s['hard_constraint_notice']} ({len(s['candidates'])} verified slots)", s["suggestion_id"])
        for s in suggestions
    ]
    public = {key: state[key] for key in ("version", "requirements", "unresolved", "candidates", "bookings")}
    public["suggestions"] = [
        {
            "suggestion_id": s["suggestion_id"],
            "version": s["version"],
            "changed_fields": s["changed_fields"],
            "before_values": s["before_values"],
            "patch": s["patch"],
            "hard_constraint_notice": s["hard_constraint_notice"],
            "candidate_ids": s["candidate_ids"],
        }
        for s in suggestions
    ]
    return (
        state["history"],
        gr.Dropdown(choices=choices, value=None),
        gr.Dropdown(choices=sug_choices, value=None),
        public,
        state["version"],
    )


def build_ui(controller=None, *, offline_test=False):
    controller = controller or BookingController(variant=os.environ.get("AGENT_VARIANT", "state"))
    controller.service.initialize()
    controller.suggestions.initialize()

    def start():
        sid = controller.service.new_session()
        history, options, sug_options, state, version = view(controller, sid)
        return sid, None, version, history, options, sug_options, state, preview(None), {}

    async def send(message, sid):
        if not sid:
            sid = controller.service.new_session()
        try:
            result = await controller.turn(sid, message)
        except BookingError as exc:
            gr.Warning(str(exc))
            result = {"proposal": None, "receipts": [], "metrics": {"code": exc.code}}
        proposal = result["proposal"]
        history, options, sug_options, state, version = view(controller, sid)
        return "", sid, proposal, version, history, options, sug_options, state, preview(proposal), {"receipts": result["receipts"], "metrics": result["metrics"]}

    async def apply_adj(suggestion_id, sid, version):
        if not suggestion_id:
            gr.Warning("Select an adjustment suggestion first.")
            history, options, sug_options, public, cur_version = view(controller, sid)
            return None, preview(None), history, options, sug_options, public, cur_version, {}
        try:
            result = await controller.apply_suggestion(sid, version, suggestion_id)
            history, options, sug_options, public, new_version = view(controller, sid)
            return None, preview(None), history, options, sug_options, public, new_version, {"receipts": result["receipts"], "metrics": result["metrics"]}
        except BookingError as exc:
            gr.Warning(str(exc))
            history, options, sug_options, public, cur_version = view(controller, sid)
            return None, preview(None), history, options, sug_options, public, cur_version, {"error": str(exc), "code": exc.code}

    def select(candidate_id, sid, version):
        try:
            proposal = controller.select(sid, version, candidate_id)
            return proposal, preview(proposal)
        except BookingError as exc:
            gr.Warning(str(exc))
            return None, preview(None)

    def cancel(booking_id, sid, version):
        try:
            proposal = controller.service.prepare(sid, version, "cancel", booking_id.strip())
            return proposal, preview(proposal)
        except BookingError as exc:
            gr.Warning(str(exc))
            return None, preview(None)

    async def confirm(sid, proposal):
        try:
            result = await controller.confirm(sid, proposal)
            state = controller.service.snapshot(sid)
            controller.service.finish_turn(sid, state["version"], result["text"])
            history, options, sug_options, public, version = view(controller, sid)
            return None, preview(None), history, options, sug_options, public, version, {"receipts": result["receipts"], "metrics": result["metrics"]}
        except Exception as exc:
            # Preserve proposal after transport failure so the user can retry
            # the same idempotency key and recover a potentially committed receipt.
            message = str(exc) if isinstance(exc, BookingError) else f"Request failed ({type(exc).__name__}); retry the same action to recover its receipt."
            gr.Warning(message)
            history, options, sug_options, public, version = view(controller, sid)
            return proposal, preview(proposal), history, options, sug_options, public, version, {"error": message}

    with gr.Blocks(title="Campus Venue Booking Assistant") as demo:
        gr.Markdown("# Campus Venue Booking Assistant\nGu LanTian · Sun HaoJun · Liu Chang")
        mode = "OFFLINE TEST: scripted parser, no model calls." if offline_test else "Chat uses a real model."
        gr.Markdown(f"**Simulated campus / One demo user / Local session** · Reference clock: {now_local().isoformat()}\n\n"
                    f"{mode} Booking and cancellation require a separate preview and confirmation. "
                    "A new message invalidates the previous preview and adjustment suggestions. Policy retrieval is a keyword baseline.")
        sid, pending, version = gr.State(None), gr.State(None), gr.State(0)
        with gr.Row():
            with gr.Column():
                chat = gr.Chatbot(label="Conversation", height=400)
                message = gr.Textbox(label="Request or requirement change", placeholder="Tomorrow, 6 people, 15:30–19:30, 120 minutes, projector, preferably C.")
                send_button = gr.Button("Send request", variant="primary")
                reset = gr.Button("New session (existing bookings remain in the database)")
            with gr.Column():
                suggestion_options = gr.Dropdown(choices=[], label="Verified adjustment suggestions (updates requirements & re-queries; no booking)")
                apply_suggestion_button = gr.Button("Apply selected adjustment")
                options = gr.Dropdown(choices=[], label="Latest verified options")
                select_button = gr.Button("Preview selected booking")
                booking_id = gr.Textbox(label="Booking ID to cancel (this session only)")
                cancel_button = gr.Button("Preview cancellation")
                summary = gr.Markdown(preview(None))
                confirm_button = gr.Button("Confirm exact action", variant="primary")
        with gr.Accordion("Current requirements, candidates and this session's bookings", open=False):
            state_json = gr.JSON()
        with gr.Accordion("Tool evidence and measured usage", open=False):
            evidence = gr.JSON()
        # Shared queue group serializes user interactions, including reset vs an
        # in-flight model request. Database version checks also guard stale clients.
        queue = dict(concurrency_id="booking-events", concurrency_limit=1)
        outputs = [sid, pending, version, chat, options, suggestion_options, state_json, summary, evidence]
        demo.load(start, outputs=outputs, **queue)
        reset.click(start, outputs=outputs, **queue)
        for event in (send_button.click, message.submit):
            event(send, [message, sid], [message] + outputs, **queue)
        apply_suggestion_button.click(
            apply_adj,
            [suggestion_options, sid, version],
            [pending, summary, chat, options, suggestion_options, state_json, version, evidence],
            **queue,
        )
        select_button.click(select, [options, sid, version], [pending, summary], **queue)
        cancel_button.click(cancel, [booking_id, sid, version], [pending, summary], **queue)
        confirm_button.click(confirm, [sid, pending], [pending, summary, chat, options, suggestion_options, state_json, version, evidence], **queue)
    return demo


def _ensure_localhost_no_proxy():
    for var in ("NO_PROXY", "no_proxy"):
        items = [x.strip() for x in os.environ.get(var, "").split(",") if x.strip()]
        for host in ("127.0.0.1", "localhost"):
            if host not in items:
                items.append(host)
        os.environ[var] = ",".join(items)


if __name__ == "__main__":
    _ensure_localhost_no_proxy()
    build_ui().queue().launch(server_name="127.0.0.1", server_port=int(os.environ.get("BOOKING_PORT", "7862")),
                             share=False, inbrowser=False, footer_links=[])
