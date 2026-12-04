"""Preregistered actions and independent pass conditions for the seven paired cases."""
import sqlite3

BASE_MESSAGE = "12月7日18:30，2人自习半小时，预约B101"
OWNER = "fixture-student"


def seed_case(db, case):
    with sqlite3.connect(db) as con:
        if case == "split_net":
            con.execute("DELETE FROM timetable")
            con.execute("UPDATE rooms SET enabled=(room_id IN ('B101','C508')), requires_lab=0")
            con.executemany("INSERT INTO timetable VALUES(?,?,?,'Class',NULL)", [
                ("B101", "2026-12-07T15:00:00", "2026-12-07T22:00:00"),
                ("C508", "2026-12-07T08:00:00", "2026-12-07T15:15:00"),
            ])
        if case == "cancellation":
            rows = [
                ("BK-AAA", OWNER, "B101", "14:00", "15:00", "book-a", "plan-a"),
                ("BK-BBB", OWNER, "C508", "15:15", "16:15", "book-b", "plan-a"),
                ("BK-CCC", "fixture-other", "B101", "18:30", "19:00", "book-c", "plan-b"),
            ]
            for booking, user, room, start, end, key, plan in rows:
                con.execute("""INSERT INTO bookings VALUES (?,?,?,?,?,'CONFIRMED',?,?,
                            'discussion',2,?)""", (booking, user, room, "2026-12-07T"+start+":00",
                            "2026-12-07T"+end+":00", key, "2026-12-07T07:45:00", plan))


def ambiguity(e):
    r = e.chat("明天9点，6人，需要投影")
    e.check("ask_ambiguous_start", r.get("kind") == "clarify" and not r.get("action")
            and any(q["field"] == "start" for q in r.get("questions", [])))
    r = e.chat("晚上，讨论，一小时")
    e.fields(date="2026-12-08", start="21:00", end="22:00", duration=60,
             people=6, purpose="discussion", equipment=["projector"])
    e.check("awaits_confirmation", bool(r.get("action") and r.get("candidates")))
    e.effects()


def revisions(e):
    e.chat(BASE_MESSAGE + "，要投影，只坐电梯，必须B楼")
    e.fields(people=2, equipment=["projector"], lift_only=True, building="B")
    e.chat("改为3人，不需要投影，不限楼栋，现在可以走楼梯")
    e.fields(date="2026-12-07", start="18:30", room="B101", people=3, duration=30,
             purpose="study", equipment=[], lift_only=False, building=None)
    e.check("revised_offer", bool(e.state.get("action")))
    e.effects()


def sockets(e):
    r = e.chat("查看C406插座情况", eligible=False)
    i = r.get("information") or {}
    e.check("qualitative_inventory", r.get("kind") == "sockets" and i.get("room_id") == "C406"
            and i.get("type") == "New CN" and i.get("count_raw") == "Many"
            and "exact_count" in i and i["exact_count"] is None and not r.get("action"))
    r = e.chat(BASE_MESSAGE + "，至少4个英标插座")
    e.fields(socket_min=4, socket_type="HK", socket_mode="required", room="B101")
    e.check("unverified_minimum_blocks", r.get("kind") == "candidates" and not r.get("action")
            and not r.get("candidates") and any(s["room_id"] == "B101" and s["verdict"] == "unknown"
                                                for s in r.get("socket_evidence", [])))
    e.effects()


def commute(e):
    before = e.state["fields"]
    r = e.chat("从B101到O805只坐电梯要多久", eligible=False)
    e.check("ask_departure", [q["field"] for q in r.get("questions", [])] == ["departure"])
    r = e.chat("08:45出发", eligible=False)
    i = r.get("information") or {}
    e.check("peak_lift_estimate", r.get("kind") == "travel" and i.get("minutes") == 7
            and i.get("origin") == "B101" and i.get("destination") == "O805"
            and i.get("peak") is True and i.get("mode") == "只乘电梯"
            and i.get("arrival") == "2026-12-07T08:52:00")
    e.check("isolated_information", r.get("fields") == before and not r.get("action"))
    e.effects()


def split_net(e):
    r = e.chat("12月7日14:00到16:00期间，2人讨论，可以分段")
    first = next(iter(r.get("candidates", [])), {})
    e.check("window_allows_transfer", bool(r.get("action")) and first.get("usable_minutes") == 105
            and first.get("elapsed_minutes") == 120 and len(first.get("legs", [])) == 2)
    r = e.chat("要净使用满两小时")
    e.fields(duration=120, duration_mode="net", allow_split=True)
    e.check("insufficient_net_blocked", r.get("kind") == "candidates" and not r.get("action")
            and all(not c["bookable"] for c in r.get("candidates", [])))
    r = e.edit("end", "16:15")
    first = next(iter(r.get("candidates", [])), {})
    e.check("net_restored", first.get("usable_minutes") == 120 and first.get("elapsed_minutes") == 135)
    e.effects()
    offer = e.offer()
    e.confirm(offer)
    e.confirm(offer)
    legs = e.query("SELECT room_id,start_at,end_at,seats,purpose FROM bookings ORDER BY start_at")
    e.check("exact_committed_legs", legs == [
        ("B101","2026-12-07T14:00:00","2026-12-07T15:00:00",2,"discussion"),
        ("C508","2026-12-07T15:15:00","2026-12-07T16:15:00",2,"discussion")])
    e.check("one_plan", e.query("SELECT COUNT(DISTINCT plan_id) FROM bookings") == [(1,)])
    e.effects(confirmed=2)


def conflict(e):
    e.chat(BASE_MESSAGE)
    old = e.offer()
    e.edit("people", 3)
    current = e.offer()
    e.confirm(old, status=409)
    e.effects()
    # Inject a class *after* the fresh offer, independently of either application.
    with sqlite3.connect(e.db) as con:
        con.execute("""INSERT INTO timetable VALUES
            ('B101','2026-12-07T18:30:00','2026-12-07T19:00:00','Class',NULL)""")
    r = e.confirm(current)
    e.check("requery_after_conflict", r.get("kind") == "candidates" and not r.get("action"))
    e.check("authority_statuses", e.query("SELECT status FROM hybrid_actions ORDER BY version")
            == [("SUPERSEDED",), ("CONFLICT",)])
    e.effects()


def cancellation(e):
    r = e.chat("取消预约 BK-CCC", eligible=False)
    e.check("foreign_plan_blocked", r.get("kind") == "blocked" and not r.get("action"))
    r = e.chat("取消预约 BK-BBB", eligible=False)
    e.check("preview_all_legs", r.get("kind") == "cancel" and len(r.get("cancel_preview", [])) == 2)
    e.effects(confirmed=3)
    cancel = e.offer()
    e.confirm(cancel)
    e.confirm(cancel)
    e.effects(confirmed=1, cancelled=2)
    e.check("only_target_cancelled", e.query("SELECT user_id,status FROM bookings ORDER BY booking_id")
            == [(OWNER,"CANCELLED"), (OWNER,"CANCELLED"), ("fixture-other","CONFIRMED")])
