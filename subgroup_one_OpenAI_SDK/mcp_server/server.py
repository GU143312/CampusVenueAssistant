from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

import os
from storage.repository import campus_dataset, database_path
from domain.query_service import QueryService, envelope
from domain.schemas import SearchRequest

mcp = FastMCP("campus-readonly")
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


@mcp.tool(annotations=READ)
def search_available_rooms(request: SearchRequest) -> dict:
    """Query simulated future slots. All hard constraints are enforced; no booking is made.
    Times use Asia/Macau (UTC+08). Required equipment may explicitly be [].
    Missing fields must be clarified. Only preferred_building is a soft preference.
    """
    return QueryService().search(request.model_dump(mode="json"))


@mcp.tool(annotations=READ)
def search_policies(query: str, top_k: int = 3) -> dict:
    """Retrieve simulated policy clauses by keyword. No match is not evidence of no restriction."""
    return QueryService().policies(query, top_k)


@mcp.tool(annotations=READ)
def get_room_schedule(room_id: str, date_local: str) -> dict:
    """Read occupied intervals for an eligible room. No occupant names or user identifiers."""
    return QueryService().schedule(room_id, date_local)


# The language-model connection remains read-only. These tools are UI-only.
if os.environ.get("CAMPUS_CONFIRM_TOOL") == "1":
    from domain.booking_service import BookingService

    @mcp.tool()
    def hybrid_workflow(operation: str, arguments: dict) -> dict:
        """Trusted UI only. Versioned dialogue, edits, and explicit confirmation."""
        from hybrid_service import HybridService
        from hybrid_contract import MessageRequest, EditRequest, ConfirmRequest, Extraction
        if operation not in ("snapshot", "turn", "edit", "confirm", "begin_extraction"):
            return envelope(code="INVALID_ARGUMENT",message="不支持的操作")
        try:
            arguments = dict(arguments)
            proposal = arguments.pop("proposal", None)
            failed = arguments.pop("extraction_error", False)
            if operation != "snapshot":
                schema = {"turn":MessageRequest,"begin_extraction":MessageRequest,"edit":EditRequest,"confirm":ConfirmRequest}[operation]
                arguments = schema.model_validate(arguments).model_dump()
            elif set(arguments) != {"session_id","user_id"}:
                raise ValueError("缺少会话标识")
            if operation == "turn":
                arguments.update(proposal=Extraction.model_validate(proposal).model_dump() if proposal else None,extraction_error=bool(failed))
            return envelope(getattr(HybridService(database_path(),"sdk"),operation)(**arguments))
        except PermissionError:
            return envelope(code="FORBIDDEN",message="操作不属于当前会话或用户")
        except ValueError as exc:
            return envelope(code="INVALID_ARGUMENT",message=str(exc)[:240])

    @mcp.tool()
    def prepare_booking(request: SearchRequest, session_id: str, user_id: str, revision: int | None = None) -> dict:
        return BookingService().prepare_booking(request.model_dump(mode="json"), session_id, user_id, revision)

    @mcp.tool()
    def confirm_booking(action_id: str, session_id: str, user_id: str, candidate_id: str | None = None) -> dict:
        return BookingService().confirm(action_id, session_id, user_id, candidate_id)

    @mcp.tool(annotations=READ)
    def list_user_bookings(user_id: str) -> dict:
        return BookingService().list_bookings(user_id)

    @mcp.tool()
    def prepare_cancel(booking_id: str, session_id: str, user_id: str) -> dict:
        return BookingService().prepare_cancel(booking_id, session_id, user_id)

    @mcp.tool()
    def invalidate_actions(session_id: str, user_id: str) -> dict:
        return BookingService().invalidate(session_id, user_id)


if __name__ == "__main__":
    mcp.run(transport="stdio")
