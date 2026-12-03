from __future__ import annotations

import uuid
from typing import Any

from fastmcp import FastMCP

from app.agent.coordinator import BookingCoordinator
from app.config import Settings
from app.db import Database
from app.schemas import BookingGoal, Intent


settings = Settings.from_env()
database = Database(settings.db_path)
database.initialize()
coordinator = BookingCoordinator(database, settings)
mcp = FastMCP("Campus Seminar Room Tools")


def _run_id(user_id: str, intent: Intent, goal: BookingGoal) -> str:
    return database.create_run(
        session_id=f"mcp-{uuid.uuid4().hex[:8]}",
        user_id=user_id,
        intent=intent.value,
        goal=goal.model_dump(mode="json"),
        status="searching",
    )


@mcp.tool
async def search_available_rooms(
    user_id: str,
    booking_date: str,
    earliest_start: str,
    duration_minutes: int,
    attendees: int,
    required_features: list[str] | None = None,
    preferred_buildings: list[str] | None = None,
    purpose: str = "discussion", room_id: str | None = None,
) -> list[dict[str, Any]]:
    """Search simulated seminar rooms. This is read-only and applies hard constraints first."""
    goal = BookingGoal(
        intent=Intent.SEARCH,
        booking_date=booking_date,
        earliest_start=earliest_start,
        duration_minutes=duration_minutes,
        attendees=attendees,
        required_features=required_features or [],
        preferred_buildings=preferred_buildings or [],purpose=purpose,room_id=room_id,
    )
    run_id = _run_id(user_id, Intent.SEARCH, goal)
    raw = await coordinator.tools.search_available_rooms(run_id, goal)
    preference = await coordinator.tools.get_user_preference(run_id, user_id)
    candidates = await coordinator.tools.rank_candidates(run_id, goal, raw, preference)
    return [item.model_dump(mode="json") for item in candidates]


@mcp.tool
async def check_booking_policy(
    booking_date: str,
    earliest_start: str,
    duration_minutes: int,
    attendees: int,
) -> dict[str, Any]:
    """Check deterministic booking policies without writing data."""
    goal = BookingGoal(
        booking_date=booking_date,
        earliest_start=earliest_start,
        duration_minutes=duration_minutes,
        attendees=attendees,
    )
    run_id = _run_id("mcp-policy", Intent.SEARCH, goal)
    return await coordinator.tools.check_booking_policy(run_id, goal)


@mcp.tool
async def list_user_bookings(user_id: str) -> list[dict[str, Any]]:
    """List confirmed bookings owned by one user."""
    goal = BookingGoal(intent=Intent.LIST_BOOKINGS)
    run_id = _run_id(user_id, Intent.LIST_BOOKINGS, goal)
    return await coordinator.tools.list_user_bookings(run_id, user_id)


@mcp.tool
async def confirm_pending_action(
    action_id: str,
    session_id: str,
    user_id: str,
    room_id: str | None = None,
    start_at: str | None = None,
    end_at: str | None = None,
) -> dict[str, Any]:
    """Confirm a server-created pending action. Arbitrary writes without a valid action are rejected."""
    result = await coordinator.confirm_action(
        action_id,
        session_id=session_id,
        user_id=user_id,
        room_id=room_id,
        start_at=start_at,
        end_at=end_at,
    )
    return result.model_dump(mode="json")


if __name__ == "__main__":
    mcp.run()

