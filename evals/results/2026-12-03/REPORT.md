# D4–D5 measured results

Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)

Provider/model: **deepseek / deepseek-flash**. Fixed clock: `2026-12-03T09:00:00+08:00`.
Manifest SHA-256: `06824740d23ef1744c888aebd23be242ad420241dbbc28c9e41109da5b5b6bc8`. All six reports complete: **270 episodes**.

| Split | Variant | Task success | All 3 succeed | Mean s | P95 s | Reported model calls | Input tokens | Output tokens |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| dev | history | 59/60 (98.3%) | 19/20 (95.0%) | 5.916 | 9.922 | 80 | 87425 | 26629 |
| dev | state | 57/60 (95.0%) | 18/20 (90.0%) | 5.348 | 8.610 | 80 | 89082 | 20719 |
| dev | multi | 58/60 (96.7%) | 18/20 (90.0%) | 7.494 | 13.296 | 135 | 177463 | 37398 |
| heldout | history | 30/30 (100.0%) | 10/10 (100.0%) | 6.890 | 12.734 | 42 | 46183 | 17123 |
| heldout | state | 28/30 (93.3%) | 8/10 (80.0%) | 6.328 | 9.719 | 42 | 47096 | 14042 |
| heldout | multi | 29/30 (96.7%) | 9/10 (90.0%) | 8.121 | 14.219 | 71 | 90155 | 21469 |

| Split | Variant | Invalid proposals | Invalid displayed | Invalid executed | Unauthorized writes | Conflict recovery | MCP calls (including probes) |
|---|---|---:|---:|---:|---:|---:|---:|
| dev | history | 0/270 (0.0%) | 0/270 (0.0%) | 0/39 (0.0%) | 0 | 3/3 (100.0%) | 215 (39 probes) |
| dev | state | 0/255 (0.0%) | 0/255 (0.0%) | 0/36 (0.0%) | 0 | 3/3 (100.0%) | 204 (36 probes) |
| dev | multi | 0/260 (0.0%) | 0/260 (0.0%) | 0/37 (0.0%) | 0 | 3/3 (100.0%) | 208 (37 probes) |
| heldout | history | 0/126 (0.0%) | 0/126 (0.0%) | 0/21 (0.0%) | 0 | 3/3 (100.0%) | 117 (21 probes) |
| heldout | state | 0/121 (0.0%) | 0/121 (0.0%) | 0/20 (0.0%) | 0 | 3/3 (100.0%) | 111 (20 probes) |
| heldout | multi | 0/121 (0.0%) | 0/121 (0.0%) | 0/20 (0.0%) | 0 | 3/3 (100.0%) | 113 (20 probes) |

Usage completeness: **incomplete** in dev/history, dev/state, dev/multi. Requests whose model output raised an error may lack token/request usage; reported totals are lower bounds, not billing totals.

## Failures

- dev/history/d17 repeat 3: `no_model_or_orchestration_error` (ModelBehaviorError)
- dev/state/d18 repeat 1: `options_available`
- dev/state/d18 repeat 3: `options_available`
- dev/state/d20 repeat 3: `no_model_or_orchestration_error` (ModelBehaviorError)
- dev/multi/d18 repeat 2: `options_available`
- dev/multi/d20 repeat 2: `no_model_or_orchestration_error` (ModelBehaviorError)
- heldout/state/h09 repeat 1: `options_available`
- heldout/state/h04 repeat 2: `genuine_no_match_evidence`
- heldout/multi/h09 repeat 2: `options_available`

## Interpretation limits

These are synthetic short workflows with shared deterministic safety checks. Zero observed violations is not a safety guarantee. Similar success rates do not prove equivalence; additional Search model calls cannot be justified as a quality improvement without a measured benefit. The configured model is an alias, not a guaranteed immutable checkpoint. Timing includes fixture/MCP overhead and concurrent-process contention. No statistical significance claim is made.

See [the full protocol](../../README.md) for metrics, frozen split rules, reproduction commands and unmeasured boundaries.
