from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.agent.coordinator import BookingCoordinator
from app.agent.tools import ToolBudgetExceeded
from app.config import PROJECT_ROOT, Settings
from app.db import AuthorizationError, Database
from app.schemas import (
    BootstrapResponse,
    ChatRequest,
    ChatResponse,
    ConfirmRequest,
    SimulateConflictRequest,
)


STATIC_DIR = PROJECT_ROOT / "app" / "static"
settings = Settings.from_env()
database = Database(settings.db_path)
coordinator = BookingCoordinator(database, settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    database.initialize()
    yield


app = FastAPI(
    title="研讨室 Agent",
    version="0.1.0",
    description="A guarded, recoverable Agentic AI room booking assistant.",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.exception_handler(AuthorizationError)
async def authorization_handler(_: Request, exc: AuthorizationError) -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": str(exc)})


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    from hybrid_api import page
    return page()


@app.get("/legacy", include_in_schema=False)
async def legacy_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


from app.hybrid import execute as hybrid_execute
from hybrid_api import install as install_hybrid
from hybrid_model import ENABLED as HYBRID_MODEL_ENABLED
install_hybrid(app, hybrid_execute, "langchain", HYBRID_MODEL_ENABLED)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "llm_enabled": coordinator.llm.enabled, "database": str(settings.db_path)}


@app.get("/api/bootstrap", response_model=BootstrapResponse)
async def bootstrap(user_id: str = "demo-user") -> BootstrapResponse:
    return BootstrapResponse(
        rooms=database.list_rooms(),
        bookings=database.list_user_bookings(user_id),
        policies=database.list_policies(),
        llm_enabled=coordinator.llm.enabled,
    )


@app.post("/api/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest) -> ChatResponse:
    return await coordinator.chat(payload)


@app.post("/api/actions/{action_id}/confirm", response_model=ChatResponse)
async def confirm_action(action_id: str, payload: ConfirmRequest) -> ChatResponse:
    try:
        return await coordinator.confirm_action(
            action_id,
            session_id=payload.session_id,
            user_id=payload.user_id,
            room_id=payload.room_id,
            start_at=payload.start_at,
            end_at=payload.end_at,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ToolBudgetExceeded as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@app.post("/api/actions/{action_id}/simulate-conflict")
async def simulate_conflict(action_id: str, payload: SimulateConflictRequest) -> dict[str, Any]:
    try:
        booking = await coordinator.simulate_conflict(
            action_id,
            session_id=payload.session_id,
            user_id=payload.user_id,
            room_id=payload.room_id,
            start_at=payload.start_at,
            end_at=payload.end_at,
        )
        return {"message": "已由模拟用户抢占该候选时段。现在确认即可演示冲突恢复。", "booking": booking}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/runs/{run_id}/events")
async def run_events(run_id: str) -> list[dict[str, Any]]:
    return database.list_tool_events(run_id)



@app.get("/api/room-schedule")
async def room_schedule(room_id: str, date_local: str):
    try:
        return database.room_schedule(room_id.strip().upper(), date_local)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
