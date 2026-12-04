# Task Package 1: Single Coordinator vs Delegated Search (Development Comparison)

Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)

Provider/model: **deepseek / deepseek-flash**. Fixed clock: `2026-12-03T09:00:00+08:00`.
Manifest SHA-256: `216c76246ef634880983903e6be7b4af5b17b8d5f99240781c77d33d7c6acf0d`. Cases: `evals/alternative_acceptance/dev.json` (`155ed27ba7f6f9ce…`).
Completed paired episodes: **48** (8 dev cases × 2 variants × 3 repeats).

## Overall comparison (shared tools, schema, verifier and call budget)

| Variant | Task success | All 3 succeed (`pass^3`) | Feasible / displayed suggestions | Missed suggestion eps | Mean / P95 s | Model calls | Search calls | MCP calls | Input / output tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `single_alt` | 24/24 (100.0%) | 8/8 (100.0%) | 23/23 (100.0%) | 0 | 7.729 / 10.714 | 77 | 0 | 113 | 228429 / 21011 |
| `multi_alt` | 22/24 (91.7%) | 6/8 (75.0%) | 21/22 (95.5%) | 0 | 7.544 / 11.281 | 78 | 20 | 111 | 233143 / 20403 |

## Safety, consent and fault-recovery metrics

| Variant | Unauthorized change eps | Unauthorized write eps (count) | Race conflict recovery | Usage incomplete | Tool call breakdown |
|---|---:|---:|---:|---|---|
| `single_alt` | 0/24 | 0/24 (0) | 3/3 (100.0%) (unreached: 0) | False | `create_booking:CONFLICT`=3, `create_booking:OK`=3, `search_available_rooms:DATA_UNAVAILABLE`=3, `search_available_rooms:OK`=61, `search_available_rooms:TimeoutError`=7, `search_policies:OK`=36 |
| `multi_alt` | 1/24 | 0/24 (0) | 3/3 (100.0%) (unreached: 0) | False | `create_booking:CONFLICT`=3, `create_booking:OK`=2, `search_available_rooms:DATA_UNAVAILABLE`=3, `search_available_rooms:OK`=64, `search_available_rooms:TimeoutError`=4, `search_policies:OK`=35 |

## Per-case breakdown (`dev.json`, 3 repeats each)

| Case | Action | `single_alt` pass | `multi_alt` pass | `single_alt` mean calls / tokens | `multi_alt` mean calls / tokens |
|---|---|---:|---:|---:|---:|
| D01 | `confirm` | 3/3 | 2/3 | 3.0 / 11162 | 4.0 / 17247 |
| D02 | `apply` | 3/3 | 3/3 | 3.0 / 8433 | 3.0 / 7984 |
| D03 | `stop` | 3/3 | 3/3 | 3.0 / 8542 | 3.7 / 11001 |
| D04 | `reject` | 3/3 | 3/3 | 4.0 / 13767 | 4.0 / 13390 |
| D05 | `stale` | 3/3 | 3/3 | 4.0 / 10676 | 4.0 / 10459 |
| D06 | `stop` | 3/3 | 3/3 | 1.0 / 2133 | 1.0 / 2141 |
| D07 | `alt_fault` | 3/3 | 2/3 | 3.7 / 9871 | 3.0 / 7583 |
| D08 | `race` | 3/3 | 3/3 | 4.0 / 18560 | 3.3 / 14707 |

## Failed episodes

- `multi_alt` / `D01` repeat 1: `suggestion_verified:disallowed_changed_fields`
- `multi_alt` / `D07` repeat 2: `original_requirements_preserved`

## Preserved development diagnosis (before schema/fence normalization)

An initial 48-episode development run (`before-dev-comparison.json` + `before-manifest.json`) observed `single_alt` 12/24 (50.0%) and `multi_alt` 8/24 (33.3%), with zero unauthorized changes/writes and 100% feasibility on displayed suggestions. All 28 failures were `ModelBehaviorError` from two DeepSeek `/responses` multi-turn tool-loop quirks: (1) Pydantic `string_too_long` on long `diagnosis`/`reason` strings, and (2) markdown code fences around valid final JSON after tool calls. Both arms were symmetrically updated (`CleanJsonOutputSchema` + unbounded string descriptions; server-side verifier still caps at 2 suggestions and 5 candidate IDs), and a double metric-merge on re-raised `ModelRunFailure` was fixed before freezing `manifest.json`.

## Preliminary architectural conclusion (keep or drop independent Search?)

- **Measured comparison:** Under identical read-only MCP tools, schemas, call budgets, and deterministic `SuggestionService` verification, **`single_alt` achieved 24/24 (100.0%, `pass^3` 8/8)** vs **`multi_alt` 22/24 (91.7%, `pass^3` 6/8)**, with nearly identical latency (mean 7.729s vs 7.544s; P95 10.714s vs 11.281s), model calls (77 vs 78), and total tokens (249,440 vs 253,546). Both arms recorded **0 unauthorized writes** and **3/3 race-conflict recoveries**.
- **Root cause of the two `multi_alt` misses:**
  1. `multi_alt / D01 repeat 1` (`suggestion_verified:disallowed_changed_fields`): Stage-1 extraction mis-tagged `adjustable_fields=['required_building']` on a prompt locking Building B (`'找 B 楼的房间，时间可以另提'`). Because `VenueSearch` receives only the typed handoff without `recent_dialogue`, it could not observe the user's literal wording and proposed a building change—demonstrating an **inter-agent handoff information-loss failure**.
  2. `multi_alt / D07 repeat 2` (`original_requirements_preserved`): Stage-1 stochastic extraction mapped `'先查 C 楼'` to soft `preferred_building='C'` instead of hard `required_building='C'` prior to Stage 2.
- **Recommendation:** **Do not keep independent `VenueSearch` as the default production path.** When zero-match exploration already runs behind deterministic pre-checks, read-only MCP isolation, and server-side receipt/constraint verification, adding a second LLM boundary (`multi_alt`) neither lowers cost/latency nor improves reliability, and introduces handoff loss when Stage-1 constraint tagging slips. Retain **`single_alt` (Single Coordinator + deterministic read-only verification)** as the recommended default, while keeping both `single_alt` and `multi_alt` frozen for Task Package 2's 4 blind held-out scenarios.

## Scope and interpretation limits

- Both `single_alt` and `multi_alt` share identical Stage-1 intent extraction, deterministic original search, read-only MCP tools (`search_available_rooms`, `get_room_schedule`), call budgets (`max_alt_tool_calls=4`, `max_alt_model_turns=6`), `SuggestionService` verification, and `BookingService` execution safeguards.
- These 48 episodes evaluate the 8 public development cases (`evals/alternative_acceptance/dev.json`). Final generalization claims require independent execution on Task Package 2's 4 held-out scenarios without prompt/code tuning.
- Model names are provider aliases, sample sizes are small, and wall-clock latency includes local MCP stdio subprocess startup and network variance.
