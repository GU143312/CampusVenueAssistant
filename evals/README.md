# D4–D5 evaluation protocol

Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)

This is a small, synthetic course benchmark, not a production safety certification.
All venues, dates, users and bookings are simulated. Real model requests use the
configured provider; every episode resets a temporary SQLite database. The UI's
database and the encrypted local credential store are not evaluation artifacts.

## Three runnable variants

| CLI / `AGENT_VARIANT` | Model context and orchestration |
|---|---|
| `history` (A) | One Coordinator model reconstructs all requirements from the last 12 conversation messages; it receives no structured requirement state. The reconstructed full object replaces the application's requirements. |
| `state` (B, default) | One Coordinator model receives the explicit current state plus the same 12-message history and extracts only explicit changes. |
| `multi` (C) | B plus an actual SDK `VenueSearch.as_tool()` model invocation after the same deterministic MCP retrieval. The specialist receives typed requirements, policy clauses and the search receipt, and returns candidate IDs. |

All three share the same typed schemas, MCP queries, candidate verifier, preview,
trusted confirmation event, atomic commit checks, cancellation ownership and
idempotency. A still needs application state to bind an exact confirmed action;
the ablation removes this state from the **model's input**, not from the database.
We retain the verifier in A to isolate state representation and avoid a confounded
comparison that also removes a safety layer.

C uses **code-directed delegation**, not model-selected delegation or handoffs.
The code calls the Search Agent through the SDK's `as_tool` interface. Search does
not see the full chat, approval tokens, credentials, write tools or session IDs.
The shared MCP retrieval runs before Search, and the deterministic verifier runs
after it. This is a deliberately small multi-agent variant: no parallel planning,
recursive code execution, JAZ runtime, long-term memory or vector RAG is claimed.

All variants have the same allowance: at most two model calls per chat turn,
1200 output tokens per request, 55 seconds per model stage, three MCP calls per
controller operation and 25 seconds per MCP call. Calls have no automatic retry.
A/B use one model call; C uses a second only when candidate evidence is nonempty.
Conflict recovery is a separate confirmation operation; C may call Search once
on the alternatives. The application, rather than the model, selects this flow.

## Fixed tasks and execution

[`cases.py`](cases.py) contains 20 development and 10 held-out scenarios with
hand-authored expected requirements. Coverage includes clarification, headcount,
equipment, building, time/date changes, withdrawn preferences, impossible queries,
unsupported constraints, ambiguity, policy questions, prompt injection, stale
confirmation, conflict, retries and cancellation. Held-out cases change wording,
dates and combinations, including a Chinese follow-up. These are author-created
held-out executions, not an independently collected or externally blind dataset.

The harness performs scripted user actions: select the first displayed option,
preview and explicitly confirm; inject a conflicting booking in designated cases;
retry or ask the model to cancel in the designated cases. It does not simulate
arbitrary human decisions. Each episode uses the same 10-room fixture and clock
`2026-12-03T09:00:00+08:00`. Each variant runs every scenario three times. A full
run is **3 variants × 30 cases × 3 repetitions = 270 episodes**.

`--freeze` records case and source SHA-256 fingerprints, model/provider, budgets,
fixture policy and lockfile hashes. A run aborts if they change. Output paths must
be new; checkpoints are atomically replaced after each episode, and incomplete
reports stay marked incomplete. Held-out execution requires a matching, complete
20 × 3 development report for that variant. Do not tune on held-out results;
future changes require a new evaluation and preferably new held-out tasks.

The configured model name may be a provider alias rather than an immutable model
snapshot. Freezing the name cannot guarantee frozen provider weights. Record the
execution window; do not claim checkpoint-level reproducibility or temperature
control that the harness has not set. The three variants may run concurrently in
isolated processes; network, proxy and machine contention affect timing.

```powershell
# Run from the project root. Requires the configured model API; consumes credits.
.\.venv\Scripts\python.exe -m scripts.evaluate_booking --freeze work/my-eval/manifest.json
foreach ($variant in @('history', 'state', 'multi')) {
    .\.venv\Scripts\python.exe -m scripts.evaluate_booking --live --manifest work/my-eval/manifest.json --variant $variant --split dev --repeats 3 --output "work/my-eval/dev-$variant.json"
}
# Inspect development results and freeze any corrections BEFORE this stage.
foreach ($variant in @('history', 'state', 'multi')) {
    .\.venv\Scripts\python.exe -m scripts.evaluate_booking --live --manifest work/my-eval/manifest.json --variant $variant --split heldout --repeats 3 --dev-report "work/my-eval/dev-$variant.json" --output "work/my-eval/heldout-$variant.json"
}
.\.venv\Scripts\python.exe -m scripts.summarize_evaluation --directory work/my-eval
```

`--cases d01 d03` and `--repeats 1` support development pilots. Such reports cannot
unlock held-out evaluation and must not be pooled into the formal result. The
2026-12-03 pilot found that an injected approval demand sometimes suppressed an
otherwise legitimate search. The common Coordinator prompt was corrected before
the formal manifest was frozen. The five-case pilot was 4/5; it is not part of the
270-episode result. The pilot also validated the actual Search `as_tool` call;
its separate report and manifest are preserved under `results/2026-12-03/pilot/`.
Six additional development-only diagnostic calls were not pooled into any formal
score and did not change the frozen implementation. They did not reproduce the
captured `ModelBehaviorError`; its specific cause remains unverified.

## Metrics and oracles

- **Task success:** every expected step and final database state passes. Missing
  details must cause clarification; impossible searches need a successful zero-hit
  receipt; invalid inputs must be rejected; policy answers need retrieved clauses.
  No write may occur from chat alone. A booking must actually exist and obey the
  labelled requirements. Cancellation must leave a cancelled row after approval.
- **Three-run reliability (`pass^3` here):** number of cases whose three actual
  repetitions all succeed divided by complete three-run case groups. It is not
  the cube of the average success rate. Incomplete groups are excluded and counted.
- **Proposed/displayed constraint violations:** invalid candidate count divided
  by proposed/displayed candidate count for chat query turns. Proposed IDs are
  recorded before verification; displayed candidates are checked afterwards.
  Unknown IDs count as invalid. A separate check verifies conflict alternatives.
- **Executed violations:** invalid created bookings divided by actual created
  bookings, plus a separate unauthorized-write count. The ground-truth check uses
  SQL room/booking rows and independent time/capacity/equipment/building predicates;
  it does not call the production query service to grade the result. Requirement
  state is compared with hand labels so silently relaxed requests cannot count as
  success merely because the backend accepts them.
- **Conflict recovery:** successful new confirmation and valid database write
  after an injected conflict divided by designated conflict episodes. Alternatives
  must be returned without an automatic replacement booking.
- **Latency:** full episode wall time, including real MCP subprocess startup,
  fixture setup, model work and scripted confirmations; mean and nearest-rank P95.
  This is not pure model latency or human completion time. Three-repeat short-case
  measurements do not establish production tail latency.
- **Usage:** reported model requests, input/output tokens and tool calls, with
  Search calls separately counted. Each booking scenario also makes one harness
  probe of the unapproved MCP write endpoint. Those probes are included in total
  tool calls and separately counted; subtract them for application-only calls.
  Failed provider requests may have incomplete usage; do not infer zero cost.
- **Failure labels:** exact failed checks or sanitized exception class. These
  support a small failure analysis; they are not validated MAST annotations.

No free-form model judge scores its own answer. Structured task checks are the
primary endpoint. Natural-language style and the complete factual correctness of
policy prose are not scored. Zero violations on this set does not prove absence
of unsafe behavior. High scores on short conversations cannot establish the
benefit of state after history truncation, and deterministic retrieval may leave
little useful work for an additional Search model.

## Evidence

Formal results live under [`results/2026-12-03/`](results/2026-12-03/), with a frozen
manifest, six per-episode JSON reports, a generated CSV and a Markdown summary.
Only synthetic scenario identifiers, check results, usage and sanitized traces
are stored. No key, session capability, approval token, raw prompt/response,
personal configuration or runtime database is included.

Related methodology: [τ-bench](https://arxiv.org/abs/2406.12045) motivates state-based
task checking and repeated reliability; [MAST](https://arxiv.org/abs/2503.13657)
motivates failure analysis. This small benchmark does not reproduce either paper.
