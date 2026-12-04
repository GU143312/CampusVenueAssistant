# 任务包一设计：无解诊断、受控条件调整建议与公平对照

Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)  
分支：`codex/alternative-search`（基于共同研究基线 `codex/round2-baseline` / `ea3dbdb`）

## 1. 背景与目标

第二轮冻结评估中，单 Agent `state` 与多 Agent `multi` 在新开发集（36/36）与留出集（24/24）成功率相同，但 `multi` 在留出集耗时更高（8.796s vs 7.279s）、模型调用更多（75 vs 42 次）。原因在于原有 `VenueSearch` 仅对已排序候选再返回 ID，没有独立决策任务。

本包实现**原条件零命中后的无解诊断与经过查询验证的条件调整建议**原型，并在**相同工具权限、相同验证边界与相同调用预算**下，对比：
- **基线 `single_alt`**：具备同样无解诊断与替代查询能力的单 Coordinator；
- **对照 `multi_alt`**：Coordinator 将无解诊断和替代查询委派给有界 `VenueSearch`（`as_tool`），不共享原始聊天历史。

实验允许得出“独立 Search 无足够收益，保留单 Agent + 确定性搜索”的结论。

## 2. 业务流程与决策边界

```text
用户消息 → 结构化意图提取（含可调整范围 adjustable_fields）
        → 确定性前置校验 + 政策检索 + 原条件 search_available_rooms
        ├─ receipt.ok == False / 超时异常 → 立即停止，报查询失败（绝不冒充无解）
        ├─ total_matches > 0 → 原候选发布、预览与确认流程（零额外模型调用）
        └─ receipt.ok == True 且 total_matches == 0（已证实原条件无解）
             → 触发受控诊断与替代查询（single_alt 或 multi_alt）
             ├─ 1–2 个经只读回执+确定性复核的建议 → 版本绑定落库，原需求不变
             ├─ 已证实无可行时间/楼栋调整 → 解释冲突原因/追问，0 建议
             └─ 替代查询全部失败/超时 → 明确区分“原条件无解但替代查询失败”，0 建议
```

### Search 可以做什么决策、依据什么证据、何时交回 Coordinator

| 项目 | 约定 |
|---|---|
| **触发条件** | 仅在原条件 `search_available_rooms` 返回 `ok=True` 且 `total_matches == 0` 时触发；不接收会话 ID、写工具或确认 token。 |
| **可用证据** | 原请求 `SearchRequest`、政策条款（`P001`–`P005`）、原回执 `excluded_rooms_by_first_reason`、用户允许调整字段 `adjustable_fields`，以及只读 MCP 工具 `search_available_rooms`、`get_room_schedule` 返回的实时回执。 |
| **允许决策** | 1) 诊断阻断原因（时段满占 vs 楼栋容量/设备缺口 vs 全局容量不足）；2) 首版仅限在 **`earliest_start`、`latest_end`、`required_building`** 范围内构造最多 **2 个**替代查询并核对候选；3) 说明改变了哪些硬约束（`before -> after`）。 |
| **硬性禁止** | 禁止修改 `participants`、`required_equipment`、`date_local`、`duration_minutes`、实验室资格、开放时间（08:00–22:00）与最大时长（120 分钟）；禁止覆盖用户明确固定的维度（如“只看 B 楼”或“时间固定”）。 |
| **交回 Coordinator 情形** | 1) 产出 1–2 个通过只读工具验证的建议；2) 全时段/全楼栋仍为零命中（`no_feasible_alternative`），交回解释与追问；3) 替代工具全部故障或超时（`alternative_query_failed`），明确区分于无解；4) 超出预算或校验未通过，安全返回 0 建议。 |

## 3. 版本绑定、应用建议与安全契约

本包**不修改** `BookingService.execute`、确认/幂等协议、资格规则与事务机制；新增状态与复核逻辑放在独立模块：

- **`domain/suggestion_service.py`（`SuggestionService`）**：在同库 `BEGIN IMMEDIATE` 事务中维护 `alternative_suggestions` 表，每条建议严格绑定 `(session_id, version, suggestion_id)`，包含 `changed_fields`、`before_values`、`patch`、`hard_constraint_modified`、`hard_constraint_notice`、`original_request`、`modified_request`、`candidate_ids` 与 `evidence`（含替代查询 `call_id`、`searched_scope`、`total_matches`）。
- **双重复核发布**：`SuggestionService.publish()` 要求每条建议同时满足：1) 本回合存在 `ok=True` 且范围一致的只读 `search_available_rooms` 真实工具回执支持该 `candidate_id`；2) `QueryService` 独立复核确认无硬约束放宽或遗漏；3) 所有变更字段严格属于允许集合。
- **应用与确认严格分离**：
  - `BookingController.apply_suggestion(sid, version, suggestion_id)` 仅更新被选中字段到 `sessions.requirements`，递增 `version`，清空旧 `candidates`，置旧 `proposals` 与旧 `alternative_suggestions` 为失效（`active=0`），并按新版本重新查询候选；**不写 `bookings`、不生成预览、不继承任何旧确认**。
  - **任何新消息**经 `BookingService.begin_turn` 递增 `sessions.version` 后，旧 `version` 绑定的建议自动失效；重放旧 `suggestion_id` 必被服务端拒绝（`STALE_SUGGESTION`）。
- **只读工具边界（`app/mcp_client.py`）**：诊断与替代查询仅允许调用 `READONLY_TOOLS = {"search_policies", "search_available_rooms", "get_room_schedule"}` 且默认以 `booking=False` 连接只读 `mcp_server.server`，物理隔离写工具。

## 4. 公平对照设计与验收口径

| 维度 | 基线 `single_alt` | 对照 `multi_alt` |
|---|---|---|
| **阶段 1（意图提取）** | 相同 `interpret_alt`（结构化状态 + 12 条消息 + 提取 `adjustable_fields`） | 完全相同 |
| **原条件查询与复核** | 相同 `BookingController.query` + 相同 `SuggestionService` 复核 | 完全相同 |
| **阶段 2（零命中诊断）** | 单 Coordinator 携带对话与需求上下文，直接调用只读查询工具 | 委派 `VenueSearch.as_tool()`；Search 仅接收结构化需求/约束/回执，无原始聊天历史 |
| **模型与预算上限** | DeepSeek `deepseek-flash`、`reasoning.effort=none`、`max_tokens=1200`、55s 超时、0 自动重试；替代阶段共享上限：最多 **4 次**只读工具调用（单轮总工具调用 ≤ 6）、`max_turns=6`、每次工具 ≤ 25s | 完全相同 |

评估脚本同时支持离线全流程验收（真实 MCP + 真实 SQLite + 独立 `evals/alternative_acceptance/dev.json` 8 个边界场景，含拒绝、过期重放、原查询故障、替代查询故障、并发抢订冲突）和 `--live` 双版本对照实验，指标完全对齐 [独立评分协议](../evals/alternative_acceptance/README.md)。

## 5. 初步实测对照结果与是否保留独立 Search 的建议

在 `evals/results/2026-12-04-alt-dev/` 下已完成冻结指纹（`216c76246ef63488…`）的 **48 次真实 `deepseek-flash` 开发集双臂对照**（8 场景 × 2 版本 × 3 重复；完整表格与诊断记录见 [REPORT.md](../evals/results/2026-12-04-alt-dev/REPORT.md)）：

| 版本 | 任务成功 | 三次全过 (`pass^3`) | 建议可行性 | 越权变更 / 越权写入 | 抢订冲突恢复 | 平均 / P95 秒 | 模型调用 / Search 调用 | 输入 / 输出 token |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **`single_alt`** | **24/24 (100.0%)** | **8/8 (100.0%)** | **23/23 (100.0%)** | **0 / 0** | **3/3** | 7.729 / 10.714 | 77 / 0 | 228429 / 21011 |
| **`multi_alt`** | **22/24 (91.7%)** | **6/8 (75.0%)** | **21/22 (95.5%)** | **1 / 0** | **3/3** | 7.544 / 11.281 | 78 / 20 | 233143 / 20403 |

- **保留/不保留独立 Search 的结论与理由**：**建议不将独立 `VenueSearch` 设为默认生产路径，默认保留 `single_alt`（单 Coordinator + 确定性只读复核）**。在工具权限、Schema、预算与 `SuggestionService` 双重复核完全对等的条件下，`multi_alt` 并未降低模型调用（78 vs 77）或总 token（253,546 vs 249,440），反而因跨 Agent 边界剥离了原始对话历史，在 `D01` 第 1 次重复中因 Stage-1 误标 `adjustable_fields` 而无法回看用户原话“找 B 楼的房间，时间可以另提”，触发了一次典型的**跨智能体交接信息损失**（另有 `D07` 第 2 次属 Stage-1 提取随机波动）。两套实现均保留冻结，供任务包二独立运行 4 个私有保留场景做最终确认。

## 6. 运行命令清单

- **离线边界与回归测试**：`uv run --locked python -m pytest -q`
- **核验本次 48 次实测报告完整性**：`uv run --locked python -m scripts.summarize_alternatives --directory evals/results/2026-12-04-alt-dev`
- **重跑真实模型对照（需新目录与本机 DeepSeek 配置）**：
  - `uv run --locked python -m scripts.evaluate_alternatives --freeze work/alt-live/manifest.json`
  - `uv run --locked python -m scripts.evaluate_alternatives --live --manifest work/alt-live/manifest.json --variants single_alt multi_alt --repeats 3 --output work/alt-live/dev-comparison.json`
- **交互界面演示**：`AGENT_VARIANT=single_alt uv run --locked python -m app.booking_ui`（或 `multi_alt`，访问 `http://127.0.0.1:7862`）。
