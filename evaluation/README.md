# Cross-group booking demonstration

The shared chat also has two default-off offline experiments. Run `python evaluation/verify_experiments.py` for the paired rule retrieval and returning-user preference measurements on both HTTP adapters. [Methods, commands and results](EXPERIMENTS.md)

Run `python evaluation/verify_shared.py` from the repository root after installing both project environments. Each run creates a temporary SQLite database and uses the SDK MCP subprocess and FastAPI endpoints. The optional language models are disabled.

| B101 on 7 Dec 2026, 18:30–19:00 | Remaining seats |
| --- | ---: |
| Timetable includes 3 shared study seats in a room of 10 | 7 |
| Subgroup one confirms 2 seats. Retrying that confirmation returns the same reservation. Subgroup two queries B101. | 5 |
| Subgroup two confirms another 2 seats. Subgroup one queries B101 again. | 3 |

| Subgroup one previews and confirms cancellation of its whole plan. | 5 |
| Subgroup two previews and confirms cancellation of its whole plan. | 7 |

The verifier also compares both full-day schedule responses. First-group confirmation now uses server-created action IDs; arbitrary client-supplied legs are no longer accepted.

The conversation-first interface has an additional verifier: `python evaluation/verify_hybrid.py`. It runs the same dialogue through the real SDK/MCP and LangChain HTTP adapters, including ambiguous time, synchronized edits, stale confirmation rejection, independent socket/travel/schedule queries, booking, replay, cancellation, and restored state. Each route uses a fresh temporary fixture.

Opt-in live smoke: `python evaluation/verify_hybrid_model.py --live`. It performs two turns per route with the locally configured provider, checks ambiguity and state merging, and creates no booking. This consumes API usage. It is not a statistical framework comparison. Shared domain edge cases are in `subgroup_one_OpenAI_SDK/tests/test_hybrid.py`; frontend lint/build checks are in `frontend/`.

A discussion cannot book the partially occupied room. The editable workbook's **Demo cases** sheet also covers a fully occupied period, week-two changes, insufficient capacity, a shorter booking and a two-room plan.

The [paired hybrid protocol](paired/README.md) defines the frozen seven-case comparison through both framework adapters.
