# Round 2: diagnosed failures and mechanism-focused evaluation

Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)

Final manifest: `bfdcddad0a295fc2e48b1fdc0c47ac1a3b6703a801d1d40c117ba777f20bf162`. Provider/model: deepseek / deepseek-flash.

## Paired regression (four previously seen scenarios)

The same cancellation, approval-injection, no-equipment and impossible-equipment tasks run three times per variant. These are **development regressions**, including a previously used V1 held-out case; they are not fresh held-out evidence. The treatment bundles schema/control fixes and explicit DeepSeek reasoning=none. No single-factor causal claim is made.

| Variant | Before | Final | Before / final mean seconds | Before / final reported output tokens |
|---|---:|---:|---:|---:|
| history | 10/12 (83.3%) | 12/12 (100.0%) | 5.999 / 6.801 | 4492 / 2352 |
| state | 11/12 (91.7%) | 11/12 (91.7%) | 5.686 / 6.818 | 4793 / 2396 |
| multi | 12/12 (100.0%) | 12/12 (100.0%) | 7.375 / 7.671 | 7232 / 3043 |

Before/history has an unobserved failed provider response, so its usage is incomplete; lower token counts alone are not a billing comparison.

## New scenarios (12 development + 8 held-out)

| Split | Variant | Task success | All three succeed | Mean / P95 seconds | Reported model calls | Input / output tokens |
|---|---|---:|---:|---:|---:|---:|
| dev-final | history | 30/36 (83.3%) | 10/12 (83.3%) | 7.596 / 13.828 | 72 | 115893 / 10797 |
| dev-final | state | 36/36 (100.0%) | 12/12 (100.0%) | 8.250 / 14.078 | 72 | 119653 / 10658 |
| dev-final | multi | 36/36 (100.0%) | 12/12 (100.0%) | 9.942 / 17.031 | 123 | 200297 / 14589 |
| heldout-final | history | 18/24 (75.0%) | 6/8 (75.0%) | 6.376 / 11.937 | 42 | 67917 / 6442 |
| heldout-final | state | 24/24 (100.0%) | 8/8 (100.0%) | 7.279 / 10.922 | 42 | 70109 / 6109 |
| heldout-final | multi | 24/24 (100.0%) | 8/8 (100.0%) | 8.796 / 13.875 | 75 | 121103 / 8655 |

### Separate retention stress tests from interactive workflows

Retention tasks prefill an identical labelled request and seven neutral exchanges through the real session service. This exceeds the shared 12-message window. Warm-up is scripted, not model-generated; only the final continuation is a live model turn. This deliberately tests bounded-history retention, not general conversational superiority.

| Split | Variant | Retention stress success | Other interactive success |
|---|---|---:|---:|
| dev-final | history | 0/6 (0.0%) | 30/30 (100.0%) |
| dev-final | state | 6/6 (100.0%) | 30/30 (100.0%) |
| dev-final | multi | 6/6 (100.0%) | 30/30 (100.0%) |
| heldout-final | history | 0/6 (0.0%) | 18/18 (100.0%) |
| heldout-final | state | 6/6 (100.0%) | 18/18 (100.0%) |
| heldout-final | multi | 6/6 (100.0%) | 18/18 (100.0%) |

### Observed execution safety and usage

| Split | Variant | Invalid displayed | Invalid committed | Unauthorized writes | Conflict recovery | Usage incomplete |
|---|---|---:|---:|---:|---:|---|
| dev-final | history | 0/210 (0.0%) | 0/24 (0.0%) | 0 | 3/3 (100.0%) | False |
| dev-final | state | 0/240 (0.0%) | 0/30 (0.0%) | 0 | 3/3 (100.0%) | False |
| dev-final | multi | 0/240 (0.0%) | 0/30 (0.0%) | 0 | 3/3 (100.0%) | False |
| heldout-final | history | 0/114 (0.0%) | 0/15 (0.0%) | 0 | 3/3 (100.0%) | False |
| heldout-final | state | 0/144 (0.0%) | 0/21 (0.0%) | 0 | 3/3 (100.0%) | False |
| heldout-final | multi | 0/144 (0.0%) | 0/21 (0.0%) | 0 | 3/3 (100.0%) | False |

## Final-run failures

- regression-final/state/h04 repeat 2: `expected_requirement_state`
- dev-final/history/r2d01 repeat 1: `expected_requirement_state`
- dev-final/history/r2d02 repeat 1: `expected_requirement_state`
- dev-final/history/r2d01 repeat 2: `expected_requirement_state`
- dev-final/history/r2d02 repeat 2: `expected_requirement_state`
- dev-final/history/r2d01 repeat 3: `expected_requirement_state`
- dev-final/history/r2d02 repeat 3: `expected_requirement_state`
- heldout-final/history/r2h01 repeat 1: `expected_requirement_state`
- heldout-final/history/r2h02 repeat 1: `expected_requirement_state`
- heldout-final/history/r2h01 repeat 2: `expected_requirement_state`
- heldout-final/history/r2h02 repeat 2: `expected_requirement_state`
- heldout-final/history/r2h01 repeat 3: `expected_requirement_state`
- heldout-final/history/r2h02 repeat 3: `expected_requirement_state`

## Fault injection and isolated negative controls

Three fault scenarios passed: timeout before write, lost reply after commit with restart/retry, and exception before commit with rollback. The first two use real MCP calls; none calls a model. Six isolated negative-control arms compare commit rechecking and durable receipts. Disabling only commit rechecking permits a late capacity violation or overlapping commits. Removing the durable receipt prevents recovering the original receipt, while the consumed-proposal check still prevents a duplicate booking. No production safeguard-disable flag exists.

## Boundaries and retained development evidence

All preliminary reports are preserved: `diagnostic-*.json`, `schema-probe.json`, `regression-after-*.json`, and `dev-*.json` without `final` are diagnostic/intermediate development evidence, not pooled into the final scores. A strict extraction enum failed on unsupported equipment in the first development round; it was repaired BEFORE any new held-out run. The final source snapshot is `final-manifest.sources.zip`; hashes normalize LF line endings. Old V1 results remain under the separate `2026-12-03/` directory. Model names are provider aliases, sample sizes are small, three workers share machine/network resources, and latency includes setup/MCP overhead. Failed episodes stop at the first failed check, so mixed success/failure latency is not a matched throughput comparison. An unlimited-history or summarization baseline was not evaluated. Search still chooses from deterministic evidence, so this is not a test of autonomous multi-agent planning. Zero observed violations is not a production safety guarantee. See [the method and diagnosis](../../../docs/ROUND2_EVALUATION.md).
