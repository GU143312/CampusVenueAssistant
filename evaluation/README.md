# Cross-group booking demonstration

Run `python evaluation/verify_shared.py` from the repository root after installing both project environments. Each run creates a temporary SQLite database and uses the SDK MCP subprocess and FastAPI endpoints. The optional language models are disabled.

| B101 on 7 Dec 2026, 18:30–19:00 | Remaining seats |
| --- | ---: |
| Timetable includes 3 shared study seats in a room of 10 | 7 |
| Subgroup one confirms 2 seats. Retrying that confirmation returns the same reservation. Subgroup two queries B101. | 5 |
| Subgroup two confirms another 2 seats. Subgroup one queries B101 again. | 3 |

| Subgroup one previews and confirms cancellation of its whole plan. | 5 |
| Subgroup two previews and confirms cancellation of its whole plan. | 7 |

The verifier also compares both full-day schedule responses. First-group confirmation now uses server-created action IDs; arbitrary client-supplied legs are no longer accepted.

A discussion cannot book the partially occupied room. The editable workbook's **Demo cases** sheet also covers a fully occupied period, week-two changes, insufficient capacity, a shorter booking and a two-room plan.
