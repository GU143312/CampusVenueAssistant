"""HTTP contract and assets; orchestration is supplied by each framework adapter."""
from pathlib import Path
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from hybrid_contract import MessageRequest, EditRequest, ConfirmRequest

WEB = Path(__file__).resolve().parents[1] / "web"


def install(app, execute, route, model_enabled=False):
    app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:8080","http://localhost:8080","http://127.0.0.1:5173"], allow_methods=["GET","POST"], allow_headers=["Content-Type"])
    router = APIRouter(prefix="/api/hybrid")

    async def invoke(operation, arguments):
        try:
            result = await execute(operation, arguments)
            return {**result, "parser_mode": "模型提取＋规则核验" if model_enabled else "规则解析（离线）", "route": route}
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except Exception:
            # Never return provider exceptions, keys, filesystem details, or raw database errors.
            raise HTTPException(503, "服务暂时不可用，结果尚未确认。请刷新当前状态；不要据此判断无房或重复提交新预约。") from None

    @router.get("/state")
    async def state(session_id: str = Query(min_length=8,max_length=100), user_id: str = Query(min_length=8,max_length=100)):
        return await invoke("snapshot", dict(session_id=session_id,user_id=user_id))

    @router.post("/message")
    async def message(payload: MessageRequest):
        return await invoke("turn", payload.model_dump())

    @router.post("/edit")
    async def edit(payload: EditRequest):
        return await invoke("edit", payload.model_dump())

    @router.post("/confirm")
    async def confirm(payload: ConfirmRequest):
        return await invoke("confirm", payload.model_dump())

    app.include_router(router)
    app.mount("/hybrid-assets", StaticFiles(directory=WEB), name="hybrid-assets")
    app.mount("/app", StaticFiles(directory=WEB / "app"), name="hybrid-app")


def page():
    return FileResponse(WEB / "app/index.html")
