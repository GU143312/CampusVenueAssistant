"""Same hybrid acceptance dialogue through SDK/MCP and LangChain HTTP adapters.

Creates only temporary fixtures. Does not require or call a paid model.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

ROOT=Path(__file__).resolve().parents[1]


def verify(route):
    from fastapi.testclient import TestClient
    if route=="sdk":
        from app.hybrid_api import app
    else:
        from app.main import app
    identity={"session_id":route+"-session-123","user_id":route+"-student-123"}
    with TestClient(app) as client:
        assert client.get("/").status_code==200
        assert "需求清单" in client.get("/").text
        state=client.get("/api/hybrid/state",params=identity).json()
        def post(endpoint,extra,status=200):
            nonlocal state
            response=client.post("/api/hybrid/"+endpoint,json={**identity,"version":state["version"],**extra})
            assert response.status_code==status,(endpoint,response.text)
            if status==200: state=response.json()
            return response.json()
        def chat(text): return post("message",{"message":text,"request_id":uuid.uuid4().hex})
        chat("12月7日9点，2个人自习半小时，B101")
        assert state["kind"]=="clarify" and not state["action"]
        chat("晚上")
        assert state["fields"]["start"]=="21:00"
        post("edit",{"field":"start","value":'"18:30"',"request_id":uuid.uuid4().hex})
        assert state["action"] and state["candidates"][0]["remaining_seats"]==7
        old=dict(action_id=state["action"]["action_id"],candidate_id=state["candidates"][0]["candidate_id"],version=state["version"])
        chat("改为那个时间")
        assert not state["action"]
        post("confirm",old,409)
        post("edit",{"field":"start","value":'"18:30"',"request_id":uuid.uuid4().hex})
        fields=state["fields"].copy()
        chat("查看C406插座情况")
        assert state["fields"]==fields and state["information"]["count_raw"]
        chat("从B101到O805只坐电梯要多久")
        assert state["questions"][0]["field"]=="departure"
        chat("08:45出发")
        assert state["information"]["peak"] and state["fields"]==fields
        chat("查看12月7日C508课表")
        assert state["information"]["busy"] and state["fields"]==fields
        chat("重新查询")
        action=dict(action_id=state["action"]["action_id"],candidate_id=state["candidates"][0]["candidate_id"])
        post("confirm",action)
        assert len(state["bookings"])==1
        post("confirm",action)
        assert len(state["bookings"])==1
        chat("取消预约 "+state["bookings"][0]["booking_id"])
        assert state["action"]["kind"]=="cancel" and len(state["cancel_preview"])==1
        post("confirm",dict(action_id=state["action"]["action_id"]))
        assert not state["bookings"]
        assert client.get("/api/hybrid/state",params=identity).json()["version"]==state["version"]
        print(json.dumps({"route":route,"result":"PASS","checks":"ambiguity, edit sync, failed-change revocation, sockets/travel/schedule isolation, confirm/replay/cancel/restore"}))


if __name__=="__main__":
    if len(sys.argv)>1:
        sys.path.insert(0,os.getcwd())
        verify(sys.argv[1])
    else:
        with tempfile.TemporaryDirectory(prefix="campus-hybrid-") as folder:
            for route,project in [("sdk","subgroup_one_OpenAI_SDK"),("langchain","subgroup_two_LangChain")]:
                path=ROOT/project
                exe=path/".venv"/("Scripts/python.exe" if os.name=="nt" else "bin/python")
                db=Path(folder)/(route+".sqlite")
                env={**os.environ,"CAMPUS_DB":str(db),"AGENT_DB_PATH":str(db),"CAMPUS_NOW":"2026-12-07T07:45:00+08:00","CAMPUS_HYBRID_LLM":"0","AGENT_ENABLE_LLM":"0","PYTHONUTF8":"1"}
                subprocess.run([exe,ROOT/"database/campus_dataset.py","--db",db],env=env,check=True,capture_output=True)
                subprocess.run([exe,Path(__file__).resolve(),route],cwd=path,env=env,check=True)
