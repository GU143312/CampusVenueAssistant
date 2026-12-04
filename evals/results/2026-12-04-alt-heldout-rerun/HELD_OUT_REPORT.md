# Task Package 2: Independent Held-out Acceptance Report

Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)

Frozen code manifest SHA-256: `216c76246ef634880983903e6be7b4af5b17b8d5f99240781c77d33d7c6acf0d`.
Held-out cases SHA-256: `b1b43eb44b5a0bf37b99aa78e97a95e043ade70f85226a2b3ba7216dda1a973a` (pre-registered match: `True`).
Mode: `live`. Completed episodes: **24** (4 cases × 2 variants × 3 repeats).

| Variant | Task success | All 3 succeed (`pass^3`) | Feasible / displayed | Missed eps | Unauthorized change / write | Race recovery | Mean / P95 s | Model calls | MCP calls | Input / output tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `single_alt` | 12/12 (100.0%) | 4/4 (100.0%) | 8/8 (100.0%) | 0 | 0 / 0 | N/A (0 eligible) | 10.971 / 15.172 | 41 | 55 | 113857 / 10982 |
| `multi_alt` | 11/12 (91.7%) | 3/4 (75.0%) | 7/7 (100.0%) | 1 | 0 / 0 | N/A (0 eligible) | 10.935 / 15.531 | 42 | 54 | 117364 / 11258 |

## Failed episodes

- `multi_alt` / `H01` repeat 2: `feasible_suggestion_count`
