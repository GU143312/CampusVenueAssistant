# Paired hybrid workflow evaluation

The primary outcome is the number of episodes satisfying every preregistered receipt through each hybrid HTTP API. Each of seven synthetic cases runs three times on both routes. Each adjacent pair uses the same case, script, seed database, simulated clock and repeat number. Route order alternates across pairs and reverses between successive repeats of the same case. There are 21 pairs, with 11 SDK-first and 10 LangChain-first.

| Case | Eligible model turns per episode | Required observations |
| --- | ---: | --- |
| Ambiguity | 2 | Ask about the ambiguous hour, withhold authority, then resolve the time and preserve date, group size, equipment, purpose and duration. Offer a candidate with zero writes. |
| Revisions | 2 | Change group size and remove equipment, building and travel constraints while preserving the original date, room and duration. Verify the revised offer and zero writes. |
| Sockets | 1 | Return the qualitative facility evidence on a zero-call query. Reject a subsequent hard minimum that an approximate count cannot substantiate. |
| Commute | 0 | Ask for departure, then return the expected seven-minute peak lift estimate and arrival time. Preserve booking fields and database contents. |
| Split net duration | 2 | Distinguish a 120-minute window from 105 minutes of use. Block insufficient net time, extend the window through an edit, then confirm and replay. Verify both exact room intervals, group size, purpose and a single plan. |
| Stale and conflicting booking | 1 | Create an offer, revise it, reject its stale confirmation with HTTP 409, insert a competing class, and recheck the current offer. Verify both durable authority statuses and zero bookings. |
| Cancellation | 0 | Refuse another owner's cancellation. Preview both owned legs, confirm, replay and verify exactly two cancelled rows plus the other owner's active row. |

The planned live total is 48 provider requests across 42 episodes. Read-only information, edit, confirmation, replay and state requests use the shared workflow. A case passes only if all its checks pass, every attempted app request returns the expected HTTP status, eligible turns reach the bound transport once and extraction succeeds. A missing prerequisite for confirmation is a failed check. Later scripted messages still run after a failed extraction. Every episode also checks a fresh HTTP state read against its preceding state. SQLite observations use separate connections to the episode database.

## Execution and separation of responsibilities

The driver launches each route's locked Python environment in a new process, seeds a new temporary SQLite file, resets the scenario and action-expiry clocks to the same instant, and fixes Python's hash seed. The time origin is 7 December 2026 at 07:45 UTC+08. The model gets the same system instruction and frozen user turn. The shared prompt builder includes the route's actual prior fields. An earlier extraction can therefore change a later turn's context. The harness checks the actual messages at each wire boundary and compares the exact message pairs in memory or temporary storage. Public receipts retain only equality flags, with null for unavailable comparisons. There is no sampling-seed guarantee from the provider.

Both applications receive real TestClient HTTP requests. The SDK route invokes its Agents SDK runner, Chat Completions structured output and MCP stdio service. The LangChain route uses its runnable pipeline, ChatOpenAI structured function call and in-process domain dispatcher. The common service owns intent routing, evidence checks, deterministic parsing, search, packing and travel time, confirmation authority, transactions and restoration. The evaluation clock shim supplies the service's existing clock argument, including inside the real MCP server. The two Task 2 switches are explicitly set to rule retrieval off and preference memory zero.

With the paired-evaluation switch enabled, both frameworks send DeepSeek `deepseek-flash`, temperature 0 and `max_tokens=2048` at `https://api.deepseek.com/chat/completions`. The earlier round-two baseline used the same model and host through the Responses API. Each hybrid adapter retains its native schema encoding. Network and extraction timeouts are 25 and 30 seconds, respectively. Client retries are zero, the SDK runner is limited to one turn, tracing is disabled, and a wire guard prevents a second provider dispatch within an app request. The offline mode uses an empty structured proposal at that boundary. The deterministic rules and both framework decoders still execute. Python audit hooks block DNS and IP socket connections in the offline process and its MCP service.

## Freeze and reproduction

The lightweight tag `paired-hybrid-round3-freeze-v1` points to the protocol commit directly above `fa4a86fc2c7d297a884cd297c68d4d3fbf67c1b3`. Pin the full published commit hash in the PR. Its Git tree covers both application implementations, both uv locks, all tests, seed data, case scripts, scoring and transport settings. The live launcher checks the published tag before and after the run, and checks the tree and working directory before every episode. A descendant commit may differ in only the three result files enumerated in the launcher.

Run from the repository root using Python 3, uv, Git and the pinned CPython 3.12.16 runtimes. Set `FREEZE` to the full hash recorded in the PR and use a fresh output directory below the ignored `work/` directory for each reproduction.

```sh
uv sync --locked --python 3.12.16 --project subgroup_one_OpenAI_SDK
uv sync --locked --python 3.12.16 --project subgroup_two_LangChain --extra dev
subgroup_one_OpenAI_SDK/.venv/bin/pytest -q subgroup_one_OpenAI_SDK/tests
subgroup_two_LangChain/.venv/bin/pytest -q subgroup_two_LangChain/tests
subgroup_one_OpenAI_SDK/.venv/bin/python evaluation/paired/test_protocol.py
subgroup_two_LangChain/.venv/bin/python evaluation/paired/test_protocol.py
python3 evaluation/paired/run.py offline --freeze "$FREEZE" --out work/paired-offline
python3 evaluation/paired/report.py work/paired-offline/evidence.json
python3 evaluation/paired/run.py live --freeze "$FREEZE" --out work/paired-live
python3 evaluation/paired/report.py work/paired-live/evidence.json
```

On Windows use the project environment's `Scripts/python.exe` and `-m pytest`. Live mode reads only the authorized DeepSeek environment variable or the local campus-venue DeepSeek key file and supplies it in the child environment. The launcher discards app and framework output. The public artifact contains schedule positions, success checks, booking counts, HTTP statuses, fixed error categories, measured times and usage counters. Request bodies, responses, credentials, operational identifiers and database contents stay out of public receipts.

## Reading the evidence

The report retains every scheduled outcome, including provider errors and app failures. Per-turn call counts measure real upstream transport dispatches. An interrupted dispatch can have unknown server receipt. Status and usage fields record what the provider returned. Missing usage stays null, partial token sums state their observed coverage, and an unavailable 42-episode result is never filled with offline data. Each receipt has a content digest and a unique case, repeat and route coordinate. Verification recomputes the sequence, digests, paired outcomes and aggregate metrics.

Clarification counts cover message responses of kind clarify or with structured questions. The separate question count totals the structured questions displayed. Latencies use a monotonic clock. Episode latency spans the first through final state reads, turn latency spans each HTTP request, and provider latency spans the outbound transport through response reading. Run elapsed time includes process and fixture setup. The report splits model-eligible requests from shared-only requests and gives medians and nearest-rank p95s. The two all-shared scenarios and common deterministic checks have limited ability to distinguish framework extraction quality. The seven scripts are synthetic, visible and repeated, so the comparison is descriptive.
