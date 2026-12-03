"""Approved hybrid contract: state, uncertainty, per-leg checks, transactional authority."""
import json
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from hybrid_service import HybridService, StaleVersion
from hybrid_rules import socket_evidence, travel_details, qualify
from hybrid_parser import extract
from hybrid_contract import empty_state

BASE = "12月7日18:30，2人自习半小时，预约B101"


@pytest.fixture
def hybrid(db, monkeypatch):
    monkeypatch.setenv("CAMPUS_NOW","2026-12-07T07:45:00+08:00")
    return HybridService(db,"test")


def chat(s,text,session="session-123",user="student-123",**extra):
    version=s.snapshot(session,user)["version"]
    return s.turn(session,user,text,version,uuid.uuid4().hex,**extra)


def approve(s,r,session="session-123",user="student-123"):
    return s.confirm(session,user,r["action"]["action_id"],r["version"],r["candidates"][0]["candidate_id"])


def test_ambiguity_followup_and_no_implicit_write(hybrid):
    r=chat(hybrid,"明天9点，6个人，要投影")
    assert not r["action"] and len(r["questions"])<=2
    assert next(x for x in r["checklist"] if x["field"]=="start")["status"]=="有歧义"
    r=chat(hybrid,"晚上，讨论，一小时")
    assert r["fields"]["start"]=="21:00" and r["fields"]["date"]=="2026-12-08"
    assert r["fields"]["people"]==6 and r["fields"]["equipment"]==["projector"]
    assert r["fields"]["duration"]==60 and not r["bookings"]
    assert not chat(hybrid,"好的")["bookings"]


def test_closing_time_and_flexible_window(hybrid):
    r=chat(hybrid,"12月7日晚上9点，2人讨论两小时")
    assert not r["action"] and "22:00" in r["message"] and r["fields"]["duration"]==120
    r=chat(hybrid,"上午9点以后")
    assert any(x["field"]=="end" and x["status"]=="待补充" for x in r["checklist"])


def test_missing_purpose_and_optional_not_assumed(hybrid):
    r=chat(hybrid,"12月7日18:30，1人预约B101半小时")
    assert r["kind"]=="clarify" and r["fields"]["duration"]==30
    assert next(x for x in r["checklist"] if x["field"]=="equipment")["status"]=="未设要求"


def test_local_changes_and_edit_preserve_other_fields(hybrid):
    chat(hybrid,BASE+"，要投影，只坐电梯，必须B楼")
    r=chat(hybrid,"改8人，不需要投影，不限楼栋，现在可以走楼梯")
    assert (r["fields"]["people"],r["fields"]["equipment"],r["fields"]["lift_only"],r["fields"]["building"])==(8,[],False,None)
    r=hybrid.edit("session-123","student-123","date",'"2026-12-08"',r["version"],uuid.uuid4().hex)
    r=chat(hybrid,"改2人")
    assert r["fields"]["date"]=="2026-12-08"


@pytest.mark.parametrize("failure",["unparsed","model","invalid_edit"])
def test_every_failed_change_revokes_old_authority(hybrid,failure):
    old=chat(hybrid,BASE)
    if failure=="model": r=chat(hybrid,"改成三个人",extraction_error=True)
    elif failure=="invalid_edit": r=hybrid.edit("session-123","student-123","people","-2",old["version"],uuid.uuid4().hex)
    else: r=chat(hybrid,"改为那个")
    assert not r["action"] and not r["bookings"]
    with pytest.raises(StaleVersion): approve(hybrid,old)


def test_restore_idempotence_ownership_and_cancel(hybrid):
    r=chat(hybrid,BASE); restored=HybridService(hybrid.path,"test").snapshot("session-123","student-123")
    assert restored["action"]==r["action"] and not restored["bookings"]
    with pytest.raises(PermissionError): approve(hybrid,r,user="another-user")
    booked=approve(hybrid,r); assert len(booked["bookings"])==1
    assert len(approve(hybrid,r)["bookings"])==1
    preview=chat(hybrid,"取消预约 "+booked["bookings"][0]["booking_id"])
    assert len(preview["bookings"])==1 and preview["kind"]=="cancel"
    result=hybrid.confirm("session-123","student-123",preview["action"]["action_id"],preview["version"])
    assert not result["bookings"]


def test_request_replay_and_stale_edit(hybrid):
    args=dict(session_id="session-123",user_id="student-123",message=BASE,version=0,request_id="request-123")
    r=hybrid.turn(**args)
    assert hybrid.turn(**args)["version"]==r["version"]
    with pytest.raises(ValueError): hybrid.turn(**{**args,"message":"改8人"})
    with pytest.raises(StaleVersion): hybrid.edit("session-123","student-123","people","8",0,"request-456")


def test_expiry_recheck_and_racing_confirm(hybrid):
    r=chat(hybrid,BASE)
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:approve(hybrid,r),range(2)))
    assert all(len(x["bookings"])==1 for x in results)
    r=chat(hybrid,"重新查询")
    hybrid.clock=lambda:10**12
    assert approve(hybrid,r)["kind"]=="expired"


def test_conflict_requery_needs_new_confirmation(hybrid):
    old=chat(hybrid,BASE.replace("2人","7人"))
    other=chat(hybrid,BASE,session="other-session",user="other-user")
    approve(hybrid,other,session="other-session",user="other-user")
    r=approve(hybrid,old)
    assert "再次确认" in r["message"] and not r["bookings"]


def test_independent_queries_do_not_mutate_booking(hybrid):
    old=chat(hybrid,BASE)
    for text,kind in [("C406是什么插座，有几个？","sockets"),("查看12月7日C508课表","schedule")]:
        r=chat(hybrid,text)
        assert r["kind"]==kind and r["information"] and r["fields"]==old["fields"] and r["version"]==old["version"]
    r=chat(hybrid,"从B101到O805，只坐电梯，要多久？")
    assert r["kind"]=="travel" and [q["field"] for q in r["questions"]]==["departure"]
    r=chat(hybrid,"08:45出发")
    assert r["information"]["peak"] and r["fields"]==old["fields"]
    applied=chat(hybrid,"应用到预约")
    assert applied["fields"]["origin"]=="B101"
    with pytest.raises(StaleVersion): approve(hybrid,old)


@pytest.mark.parametrize("plug,count,wanted,verdict",[("New CN","4","CN","met"),("New CN","About 4","CN","unknown"),("New CN","Many","CN","unknown"),("New CN","Unknown","CN","unknown"),("Mixed","10","CN","unknown"),("HK","4","CN","unmet")])
def test_socket_precision(plug,count,wanted,verdict):
    assert socket_evidence({"socket_type":plug,"socket_count":count},{"socket_type":wanted,"socket_min":4})["verdict"]==verdict


def test_socket_hard_preference_and_removal(hybrid):
    r=chat(hybrid,BASE+"，至少4个英标插座")
    assert not r["action"] and "无法核验" in r["message"]
    r=chat(hybrid,"改为偏好")
    assert r["action"] and r["candidates"][0]["sockets"][0]["verdict"]=="unknown"
    r=chat(hybrid,"取消插座要求")
    assert r["kind"]=="candidates" and r["fields"]["socket_mode"] is None


def test_travel_actual_departure_arrival_and_sort(hybrid):
    r=chat(hybrid,"12月7日18:30，2人自习半小时，从LIB3出发，18:00出发，通勤最短优先")
    durations=[c["approach"]["minutes"] for c in r["candidates"]]
    assert durations and durations==sorted(durations)
    assert all(c["approach"]["departure"].endswith("18:00:00") for c in r["candidates"])
    r=chat(hybrid,"18:30出发，通勤最多1分钟")
    assert not r["action"]


def test_unknown_model_patch_must_be_verified(hybrid):
    r=chat(hybrid,BASE)
    r=chat(hybrid,"那就那样吧",proposal={"changes":[{"field":"people","value_json":"1","evidence":"那样"}],"unresolved":[]})
    assert not r["action"] and "模型" in r["message"]


def test_split_net_window_and_second_leg_socket(hybrid):
    req=dict(date="2026-12-07",start="14:00",end="16:00",duration=120,duration_mode="net",people=2,purpose="study",equipment=[],flexible=False,allow_split=True,lift_only=False,socket_type="HK",socket_min=None,socket_mode="required")
    candidate={"legs":[{"room_id":"B101","start_at":"2026-12-07T14:00:00","end_at":"2026-12-07T15:00:00"},{"room_id":"C508","start_at":"2026-12-07T15:15:00","end_at":"2026-12-07T16:00:00"}]}
    with sqlite3.connect(hybrid.path) as con:
        con.row_factory=sqlite3.Row
        con.execute("UPDATE rooms SET socket_type='None',socket_count='0' WHERE room_id='C508'")
        r=qualify(con,candidate,req)
        assert r["usable_minutes"]==105 and r["elapsed_minutes"]==120
        assert any("120" in p for p in r["problems"]) and any("插座" in p for p in r["problems"])
        r=qualify(con,candidate,{**req,"duration_mode":"window","socket_mode":None})
        assert not r["problems"] and r["transfers"][0]["gap_minutes"]==15


def test_database_failure_is_not_no_availability(hybrid):
    with pytest.raises(sqlite3.OperationalError): HybridService(hybrid.path.parent/"missing.sqlite","test").snapshot("session-123","student-123")


def test_split_search_confirm_and_atomic_cancel(hybrid):
    # Controlled fixture with exactly one possible two-room itinerary.
    with sqlite3.connect(hybrid.path) as con:
        con.execute("DELETE FROM timetable")
        con.execute("UPDATE rooms SET enabled=CASE WHEN room_id IN ('B101','C508') THEN 1 ELSE 0 END, requires_lab=0")
        con.executemany("INSERT INTO timetable VALUES(?,?,?,'Class',NULL)",[
            ('B101','2026-12-07T15:00:00','2026-12-07T22:00:00'),
            ('C508','2026-12-07T08:00:00','2026-12-07T15:15:00')])
    r=chat(hybrid,"12月7日14:00到16:00期间，2人讨论，可以分段")
    assert r["action"] and r["candidates"][0]["usable_minutes"]==105
    old=r
    r=chat(hybrid,"要净使用满两小时")
    assert not r["action"] and all(not c["bookable"] for c in r["candidates"])
    with pytest.raises(StaleVersion): approve(hybrid,old)
    r=hybrid.edit("session-123","student-123","end",'"16:15"',r["version"],uuid.uuid4().hex)
    assert r["candidates"][0]["usable_minutes"]==120 and len(r["candidates"][0]["legs"])==2
    booked=approve(hybrid,r)
    assert len(booked["bookings"])==2 and len({b["plan_id"] for b in booked["bookings"]})==1
    preview=chat(hybrid,"取消预约 "+booked["bookings"][1]["booking_id"])
    assert len(preview["cancel_preview"])==2
    cancelled=hybrid.confirm("session-123","student-123",preview["action"]["action_id"],preview["version"])
    assert not cancelled["bookings"]


def test_refresh_room_metadata_prevents_old_socket_guarantee(hybrid):
    with sqlite3.connect(hybrid.path) as con:
        con.execute("UPDATE rooms SET socket_type='HK',socket_count='4' WHERE room_id='B101'")
    r=chat(hybrid,BASE+"至少4个英标插座")
    assert r["action"]
    with sqlite3.connect(hybrid.path) as con:
        con.execute("UPDATE rooms SET socket_count='Unknown' WHERE room_id='B101'")
    refreshed=approve(hybrid,r)
    assert not refreshed["bookings"] and not refreshed["action"] and "再次确认" in refreshed["message"]


def test_destination_library_and_peak_wait_are_symmetric():
    from booking_rules import journey
    now=datetime(2026,12,7,8,45)
    assert journey('N301','LIB3',now,True)==journey('LIB3','N301',now,True)>0
    assert journey('LIB1','LIB3',now,True)<journey('N101','LIB3',now,True)
    assert travel_details('B101','O805',now,True)['minutes'] > travel_details('B101','O805',now.replace(hour=8,minute=0),True)['minutes']


def test_model_cannot_invent_missing_optional_requirements(hybrid):
    proposal={"changes":[],"unresolved":[{"field":"socket_type","evidence":"插座","reason":"请选择插座类型"}]}
    r=chat(hybrid,BASE,proposal=proposal)
    assert r["action"] and r["fields"]["socket_type"] is None


def test_api_error_contract_and_write_schema(hybrid):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from hybrid_api import install
    async def fail(operation,arguments):
        raise RuntimeError("sensitive internal details")
    app=FastAPI();install(app,fail,"test")
    with TestClient(app) as client:
        result=client.get('/api/hybrid/state',params={'session_id':'session-123','user_id':'student-123'})
        assert result.status_code==503 and 'sensitive' not in result.text
        assert client.post('/api/hybrid/confirm',json={}).status_code==422
        assert client.options('/api/hybrid/message',headers={'Origin':'http://127.0.0.1:8080','Access-Control-Request-Method':'POST'}).status_code==200
        assert 'access-control-allow-origin' not in client.options('/api/hybrid/message',headers={'Origin':'https://unrelated.example','Access-Control-Request-Method':'POST'}).headers


def test_query_timeout_revokes_old_confirmation(hybrid,monkeypatch):
    old=chat(hybrid,BASE)
    def unavailable(*args,**kwargs): raise TimeoutError('simulated failure')
    monkeypatch.setattr(hybrid,'_search',unavailable)
    r=chat(hybrid,'改3人')
    assert r['kind']=='error' and not r['action'] and not r['bookings']
    with pytest.raises(StaleVersion): approve(hybrid,old)


def test_unsupported_requirement_can_be_explicitly_removed(hybrid):
    assert not chat(hybrid,BASE+'，要靠窗')['action']
    assert chat(hybrid,'取消靠窗要求')['action']


def test_pending_model_revokes_old_actions_before_network_reply(hybrid):
    old=chat(hybrid,BASE)
    args=dict(session_id='session-123',user_id='student-123',message='改3人',version=old['version'],request_id='model-request-123')
    pending=hybrid.begin_extraction(**args)
    assert not pending['action'] and pending['version']>old['version']
    with pytest.raises(StaleVersion): approve(hybrid,old)
    assert hybrid.begin_extraction(**args)['version']==pending['version']
    newer=hybrid.edit('session-123','student-123','people','4',pending['version'],'new-edit-123')
    with pytest.raises(StaleVersion): hybrid.turn(**{**args,'version':pending['version']})
    assert newer['fields']['people']==4
