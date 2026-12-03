"""Opt-in two-turn live extraction smoke, with temporary DBs and no booking writes."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

ROOT=Path(__file__).resolve().parents[1]


def worker(route):
    from fastapi.testclient import TestClient
    if route=='sdk':
        from app.hybrid_api import app
    else:
        from app.main import app
    with TestClient(app) as client:
        identity={'session_id':'live-session-'+uuid.uuid4().hex,'user_id':'live-user-'+uuid.uuid4().hex}
        version=0
        for turn,message in enumerate(('明天9点，6个人，要投影','晚上，讨论，一小时')):
            result=client.post('/api/hybrid/message',json={**identity,'version':version,'message':message,'request_id':uuid.uuid4().hex})
            assert result.status_code==200,result.status_code
            data=result.json();version=data['version']
            assert not data['bookings']
            assert not any('模型提取失败' in item.get('reason','') for item in data['checklist']), 'provider extraction failed'
            if turn==0:
                assert data['kind']=='clarify' and not data['action']
            else:
                assert data['fields']['start']=='21:00' and data['fields']['people']==6 and data['fields']['purpose']=='discussion'
                assert data['kind']=='candidates', data['message']
        print(route+': PASS live model + shared ambiguity/confirmation guards; no booking created')


if __name__=='__main__':
    if len(sys.argv)==2 and sys.argv[1] in ('sdk','langchain'):
        sys.path.insert(0,os.getcwd());worker(sys.argv[1])
    elif sys.argv[1:]==['--live']:
        with tempfile.TemporaryDirectory(prefix='campus-live-') as temp:
            for route,project in [('sdk','subgroup_one_OpenAI_SDK'),('langchain','subgroup_two_LangChain')]:
                folder=ROOT/project;exe=folder/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python');db=Path(temp)/(route+'.sqlite')
                env={**os.environ,'PYTHONUTF8':'1','CAMPUS_DB':str(db),'AGENT_DB_PATH':str(db),'CAMPUS_NOW':'2026-12-07T07:45:00+08:00','CAMPUS_HYBRID_LLM':'1','AGENT_ENABLE_LLM':'0','LANGSMITH_TRACING':'false'}
                subprocess.run([exe,ROOT/'database/campus_dataset.py','--db',db],check=True,env=env,capture_output=True)
                subprocess.run([exe,Path(__file__).resolve(),route],check=True,cwd=folder,env=env)
    else:
        raise SystemExit('Explicit live opt-in required: python evaluation/verify_hybrid_model.py --live')
