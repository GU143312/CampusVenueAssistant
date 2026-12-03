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


# The optional language-model client only connects to the read-only tool set.
if os.environ.get("CAMPUS_CONFIRM_TOOL") == "1":
    @mcp.tool()
    def confirm_booking(request: SearchRequest, candidate_id: str, user_id: str, request_id: str, legs: list[dict]) -> dict:
        """Commit the exact candidate explicitly selected in the form."""
        try:
            from contextlib import closing
            from storage.repository import connect_readonly
            with closing(connect_readonly()) as con:
                replay = con.execute("SELECT 1 FROM bookings WHERE plan_id=? AND user_id=?",(request_id,user_id)).fetchone()
            if not replay:
                result = QueryService().search(request.model_dump(mode="json"))
                if not result["ok"]:
                    return result
                keys = ("room_id","start_at","end_at")
                candidate = next((c for c in result["data"]["candidates"] if
                    c["candidate_id"]==candidate_id and [{k:l[k] for k in keys} for l in c["legs"]] == legs),None)
                if candidate is None:
                    return envelope(code="CONFLICT",message="所选时段已变化，请重新查询。")
            bookings, duplicate = campus_dataset.reserve(database_path(),user_id,legs,request.purpose,
                request.participants,request_id,campus_dataset.scenario_now(),equipment=request.required_equipment)
            return envelope({"bookings":bookings,"replayed":duplicate})
        except (ValueError,KeyError) as exc:
            return envelope(code="CONFLICT",message=str(exc))


if __name__ == "__main__":
    # stdout belongs exclusively to MCP protocol traffic.
    mcp.run(transport="stdio")
