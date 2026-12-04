# Paired evaluation results

The registered live comparison is pending local DeepSeek credential availability. It has completed **0 of 42 episodes, with 0 authorized provider calls**. The published freeze is `ae45dffd1eb58b597d79e18b87c37195ad66df9b`, with tree `ac5aa79413768b955e0706ca24348ca9283685eb`.

## Frozen offline run

Both routes passed all seven cases on each repeat. The full schedule took **59.047 seconds**. All 24 paired extraction prompts matched exactly. The harness observed 48 native framework requests served by fixtures, 162 shared-only app requests and zero external calls. Provider tokens and provider latency are unavailable. All 21 case/repeat pairs passed on both routes.

| Route | Successful episodes | App requests | Fixture extractions | Shared-only requests | Clarification turns / questions | Episode median / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Agents SDK and stdio MCP | 21/21 | 105 | 24 | 81 | 6 / 9 | 1,677 / 2,336 ms |
| LangChain runnable | 21/21 | 105 | 24 | 81 | 6 / 9 | 174 / 191 ms |

Run `python3 evaluation/paired/report.py evaluation/paired/results/offline.json` to verify all 42 unique receipts, the schedule and the aggregate calculations. The output records zero unexpected HTTP, extraction or transport errors. The stale-confirmation case includes the expected HTTP 409. SQLite checks cover zero writes before confirmation, the exact split reservation and the owned cancellation. Route timing includes the SDK's real stdio MCP launches. [Offline evidence](offline.json)

## Scope and deviations

The fixture returns a valid empty extraction. These offline checks exercise framework request construction, structured-response decoding, domain rules and SQLite effects. Model accuracy, live availability, token use and provider latency require the registered live run. A shared-only case can succeed through either route without measuring model extraction.

Before the freeze, an engineering probe intercepted the `httpx` package while the locked OpenAI clients used `httpx2`. Ten eligible messages across eight setup episodes failed extraction using a dummy credential. Two additional diagnostic requests with that dummy credential reached the official host and returned HTTP 401. The transport count and upstream status for the first ten attempts are unknown. Two of the eight setup episodes passed using only shared deterministic work. These development observations used no authorized key and yielded no genuine model completions. The frozen implementation intercepts the locked transport and independently blocks DNS and IP connections in offline processes. Both route environments pass the socket-blocking test.

## Verification

| Command | Result |
| --- | --- |
| `uv sync --locked --python 3.12.16 --project subgroup_one_OpenAI_SDK` | Locked SDK environment installed and checked |
| `uv sync --locked --python 3.12.16 --project subgroup_two_LangChain --extra dev` | Locked LangChain environment installed and checked |
| `subgroup_one_OpenAI_SDK/.venv/bin/pytest -q subgroup_one_OpenAI_SDK/tests` | 108 passed, 4 skipped |
| `subgroup_two_LangChain/.venv/bin/pytest -q subgroup_two_LangChain/tests` | 15 passed |
| Each project Python running `evaluation/paired/test_protocol.py` | Four tests passed in each environment |
| `python3 evaluation/verify_hybrid.py` | Both application routes passed |

See the [protocol and reproduction commands](../README.md).
