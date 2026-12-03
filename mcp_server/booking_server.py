"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.

Separate write-capable MCP endpoint. No tool can mint or approve a proposal.
"""
from mcp.types import ToolAnnotations

from domain.booking_service import BookingService
from mcp_server.server import mcp


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False))
def create_booking(session_id: str, confirmation_token: str, request_key: str) -> dict:
    """Commit an application-approved proposal; retries must reuse request_key."""
    return BookingService().execute(session_id, confirmation_token, request_key, "create")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False))
def cancel_booking(session_id: str, confirmation_token: str, request_key: str) -> dict:
    """Cancel this session's application-approved booking; repeat-safe."""
    return BookingService().execute(session_id, confirmation_token, request_key, "cancel")


if __name__ == "__main__":
    mcp.run(transport="stdio")
