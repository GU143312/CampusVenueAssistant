"""Public v2 room fields shared by both frameworks."""

SCHEMA_VERSION = "campus_schema_v2"
ROOM_FIELDS = (
    "room_id",
    "room_name",
    "building",
    "capacity",
    "equipment",
    "enabled",
    "requires_lab",
    "socket_type",
    "socket_count",
    "route_note",
)
EQUIPMENT_LABELS = {"projector": "投影", "whiteboard": "白板"}
