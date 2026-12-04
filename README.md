# 校园场地预约与冲突处理助手

Team: Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)

[![CI](https://github.com/GU143312/CampusVenueAssistant/actions/workflows/ci.yml/badge.svg)](https://github.com/GU143312/CampusVenueAssistant/actions/workflows/ci.yml)

BSAI408 课程项目，OpenAI Agents SDK + MCP。全部场地、预约和政策均为模拟数据，不连接学校系统。

**组员共同研究基线：`codex/round2-baseline` 分支。** 获取、版本锁定和分工见 [TEAM_BASELINE](docs/TEAM_BASELINE.md) 与 [任务书](docs/TEAM_NEXT_TASKS.md)。远端 `main` 的 `2617f20` 已采用双子项目及另一套共享数据库契约；本分支保留两轮评估所用的独立实现，尚未合入该布局。请使用本分支配套的初始化脚本，不要将共享库直接用于本分支的预约入口。

项目包含两个入口：保留原来的离线只读表单；预约聊天入口支持结构化需求状态、未解决条件持久化、明确确认、事务写入、取消、幂等重试和冲突后重新查询。已有三个编排版本和两轮真实模型评估。自然语言由真实模型提取，查询和执行由应用代码控制。模型不直接产生预约成功回执。

## D1—D3：运行预约聊天

在项目目录打开 PowerShell，安装依赖并配置自己的 API Key 和可用模型：

```powershell
uv sync --locked
.\.venv\Scripts\python.exe -m scripts.configure_api set --provider deepseek
.\Run-Booking.ps1
```

已有配置可跳过 `configure_api set`。打开 `http://127.0.0.1:7862`。只监听本机，不生成公网链接；默认使用独立的 `data/booking.sqlite`，不会重置已有库，也不会写入旧 proposal 的 `data/demo.sqlite`。首次启动创建模拟场地与预约，后续启动保留记录。

固定参考时间为 **2026-12-03 09:00 UTC+08**，数据覆盖 12 月 3—9 日；这是可重复演示时钟。更换演示周时使用新的数据库路径和配套时钟。非 Windows 环境设置 `MODEL_PROVIDER=deepseek`、`DEEPSEEK_API_KEY`、`AGENT_MODEL=deepseek-flash`、`CAMPUS_DB`（新库路径）与 `CAMPUS_NOW=2026-12-03T09:00:00+08:00` 后运行：

```bash
uv run --locked python -m scripts.init_booking --base-date 2026-12-03
uv run --locked python -m app.booking_ui
```

`.env.example` 不会自动加载。当前采用 **DeepSeek `deepseek-flash` + OpenAI Agents SDK + MCP**，SDK 与模型供应商是不同层。DeepSeek 请求固定发往 `https://api.deepseek.com/responses`；OpenAI 供应商固定发往 `https://api.openai.com/v1/responses`。`OPENAI_BASE_URL` 不参与路由，避免把一个供应商的 Key 发到另一个地址。

按用户要求复用既有 Deep Research 项目的 DeepSeek Key，仅加密保存于本机配置；源项目未改，密钥不写入代码、文档、测试或 Git。供应商、模型与 Key 绑定保存，旧版 OpenAI 配置可兼容读取；切换供应商时不会回退使用另一供应商的密钥。

模型客户端使用已有环境代理；Windows 无环境代理时读取系统代理，不修改系统设置。真实模型调用消耗 API 额度；云端 tracing 关闭，Responses 请求设置 `store=False`。DeepSeek 的 Responses 兼容性由服务商定义，不能把参数兼容视为额外的数据留存承诺。

### 演示流程

1. 输入 `We are 6 people. Find a room.`，系统追问缺失条件。
2. 输入 `2026-12-04, between 15:30 and 19:30, for 120 minutes, projector required, preferably Building C.`，查看候选、政策条款和 MCP 回执。
3. 选择时段，点击 **Preview selected booking**，展示具体房间、时间、人数、设备和需求版本，此时不写预约。
4. 输入 `Change the number of participants to 12. Keep all other requirements.`，旧预览失效，重新查询，候选必须满足最新人数。
5. 重新选择、预览，再点击 **Confirm exact action**。仅数据库提交成功后显示 booking ID。
6. 在取消框填入本会话的 booking ID，点击 **Preview cancellation**，核对后再点击 **Confirm exact action**。自然语言请求取消也只产生预览。

查询后时段被占用时，提交返回 `CONFLICT`，重新查询替代方案并要求再次选择/确认，不自动换房。下方验收脚本可稳定注入此场景。响应丢失后保留原预览，重试同一动作可恢复已保存的回执。

### 状态、确认与执行边界

```text
用户消息 → 单次模型结构化提取 → 版本化需求状态
         → 政策检索 + MCP 场地查询 → 确定性候选复核
         → 具体动作预览 → 用户点击确认
         → MCP 写工具 → SQLite 事务复查 + 写入 + 持久回执
              冲突 → 重查 → 新预览 → 新确认
```

- 每条新的用户消息保守递增任务版本，清空旧候选、撤销旧预览；只更新明确变化字段，未提到的条件保留。异步旧结果不能覆盖新版本。
- 歧义或不支持的条件写入持久 `unresolved` 状态，必须明确解决/撤回后才可继续查询和预览；改人数不会自动遗忘之前的未知设备要求。权限说明不再阻断条件完整的合法查询。
- 模型不持有数据库、确认 token 或写工具；短期上下文是最新结构化条件和最近 12 条消息。模型文本不是业务成功凭证。
- 预览绑定会话、版本、准确候选或取消目标，有效期 10 分钟（真实经过时间）。确认是可信应用事件，**没有 approve MCP 工具**。
- `BEGIN IMMEDIATE` 串行化写入；在事务持锁期间复查日期、时长、容量、设备、楼栋、资格及重叠，然后写入预约与回执。同一时段的并发竞争仅允许一个成功。
- `request_key` 绑定会话、动作及确认 token。相同请求返回原回执，键用于其他动作则拒绝；确认消费后不能换新请求编号再订一次。
- 只能取消本会话创建的预约，不能取消种子或其他会话预约。新会话不会删除旧记录，目前没有跨浏览器会话找回功能。
- 默认 `state` 和 `history` 每次聊天 1 次模型请求；`multi` 在有候选时增加 1 次 Search 调用，共同上限为 2 次，每次最多 1200 输出 token、55 秒模型阶段超时。每次 MCP 调用 25 秒超时，每次控制器操作最多 3 次工具调用；冲突恢复属于独立确认操作。记录延迟、token、工具状态和候选拒绝数，无自动模型重试。

这是本机单演示用户原型；会话 ID 是应用内部能力标识，不是生产登录认证。不支持真实校园系统、多用户账户、改期或长期偏好。多 Agent 与正式评估见下方 D4—D5。政策检索仍为关键词检索，不宣称向量 RAG 或 JAZ 复现。

### 新增代码入口

| 文件 | 职责 |
|---|---|
| `agent_layer/dialogue.py` | SDK 结构化意图提取、字段变更、使用量统计 |
| `app/booking_controller.py` | 追问、MCP 查询、复核、确认提交、冲突恢复 |
| `domain/booking_service.py` | 持久会话、版本、确认、事务、幂等与取消归属 |
| `mcp_server/booking_server.py` | 3 个查询工具 + `create_booking` / `cancel_booking` |
| `app/booking_ui.py` | 英文聊天、候选、动作预览、确认、证据与状态 |
| `app/model_transport.py` | 使用现有环境/Windows 系统代理连接模型 |
| `scripts/check_booking.py` | 临时数据库上的完整闭环验收，可选真实模型 |

### 验证命令与结果边界

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m scripts.check_booking --report work/booking-offline.json
.\.venv\Scripts\python.exe -m scripts.check_booking --live --report work/booking-live.json
.\.venv\Scripts\python.exe -m compileall -q app agent_layer domain mcp_server storage scripts
```

不带 `--live` 时只替换解析器，MCP 子进程、数据库、确认、冲突和取消均实际执行，不能据此宣称模型成功率。`--live` 用 3 次真实模型调用验证追问、补全、人数变更，然后验证完整事务闭环；这是冒烟验收，不是 30 场景评估。两种脚本使用临时库，不影响正在演示的预约。

2026-12-03 验证记录（本地 `main`，开发基点 `0fd8986`，未提交/推送）：

| 检查 | 实测结果 |
|---|---|
| `python -m pytest -q`（使用项目 `.venv`） | **78 passed in 30.12s**；包括原只读回归、旧确认失效、候选伪造过滤、异步旧结果、持久幂等、取消归属、约束变化、并发抢占、供应商隔离与真实 MCP 往返 |
| `python -m scripts.check_booking --report work/booking-offline.json` | 9 项闭环检查通过，解析器为脚本替身，MCP 和事务为真实执行 |
| `python -m scripts.check_booking --live --report work/booking-live.json` | **DeepSeek `deepseek-flash` 真实模型通过**：追问 → 条件补全 → 6→12 人 → 旧确认拒绝 → 注入抢占冲突 → 不自动写入替代 → 重新确认 → 幂等重试 → 取消 |
| 该次 live 的 3 次模型请求 | 输入共 3305 token、输出共 574 token；三个聊天回合总耗时分别 2.453 / 4.828 / 4.844 秒，仅是单次验收观测，不能作为 P95 或成功率结论 |
| 浏览器实际交互 | 英文追问及补全、中文“改成12个人”、旧预览撤销、重新预览并预约、独立确认取消均通过；测试预约已取消 |
| `python -m compileall -q app agent_layer domain mcp_server storage scripts` | 通过 |
| `git diff --check` | 通过；原有 `app/ui.py` 有 Git 行尾规范提示，无空白错误 |

修复记录：首次模型调用遭遇连接失败，补上 Windows 系统代理读取（包括只有 NO_PROXY 环境变量时的回退）；之后发现旧模型字段无效及原 OpenAI 账户额度不足。按用户要求切换并复用 Deep Research 的 DeepSeek 配置后，真实模型验收通过。另修复种子与冲突注入 SQLite 连接未显式关闭导致 Windows 临时目录清理失败的问题。失败不计作通过；未更改系统代理、未给账户充值。

以上为 D1—D3 的历史验收记录；30 场景、留出集与重复可靠性的后续结果见下方。长期运行、跨机器预约 UI、本次远端 CI 及跨组 LangGraph 比较仍未验证。已将不调用模型的预约验收加入 CI 配置，没有推送触发远端运行。

## D4—D5：编排对照与可复现评估

三个版本已接入相同控制器、MCP 工具和事务后端：

| 版本 | 实际差异 | 共同边界 |
|---|---|---|
| A `history` | 一个 Coordinator 仅根据最近 12 条对话重建完整需求，不向模型提供结构化状态 | 相同 schema、政策检索、候选复核、独立确认、事务复查和幂等 |
| B `state`（默认） | 一个 Coordinator 接收当前结构化需求和对话，只提取明确变更 | 同上 |
| C `multi` | B 加真实 `VenueSearch.as_tool()` 模型调用，依据需求和 MCP 证据返回候选 ID，再由确定性代码复核 | 同上；Search 不持有会话、确认 token 或写工具 |

A 仍在应用中保存准确动作以执行确认；去掉的是**模型输入里的显式状态**。保留共同复核器，使 A/B 主要比较需求记忆方式，B/C 比较增加 Search 的成本与收益。C 是代码决定委派的最小多 Agent 编排，Search 使用同一检索结果，不宣称自主规划、递归执行或不同模型能力。

需要切换演示版本时，停止原预约入口后启动：

```powershell
$env:AGENT_VARIANT = 'multi'  # history / state / multi
.\Run-Booking.ps1
# 恢复默认：$env:AGENT_VARIANT = 'state'
```

### 评估方法

固定 **30 场景 = 20 开发 + 10 留出**，每个版本各重复 3 次，共 270 个 episode。每次重建独立临时数据库；使用相同模型别名、模拟数据、时钟、工具和调用预算。覆盖多轮追问、条件更新、中文输入、非法/无解请求、对抗提示、旧确认、抢占冲突、重试与取消。

评分同时检查手写的需求标签、候选约束和实际数据库终态，不能以模型自称成功计分。分别统计任务成功、三次全部成功（`pass^3`）、复核前/后的违规候选、实际违规写入、冲突恢复、延迟与 token。完整规则、分母及限制见 [评估协议](evals/README.md)。

正式运行前冻结代码、场景、模型配置、规则与依赖文件指纹；留出集必须使用对应的完整开发集报告启动。失败计入结果，不用重试结果替换，不依据留出集调整提示词。DeepSeek 的模型名称是供应商别名，不能声称冻结了模型权重。

```powershell
.\.venv\Scripts\python.exe -m scripts.evaluate_booking --freeze work/my-eval/manifest.json
.\.venv\Scripts\python.exe -m scripts.evaluate_booking --live --manifest work/my-eval/manifest.json --variant state --split dev --repeats 3 --output work/my-eval/dev-state.json
.\.venv\Scripts\python.exe -m scripts.evaluate_booking --live --manifest work/my-eval/manifest.json --variant state --split heldout --repeats 3 --dev-report work/my-eval/dev-state.json --output work/my-eval/heldout-state.json
```

上述命令会真实消耗 API 额度；不覆盖已有报告。其余两个版本与六份报告汇总命令见评估协议。不能把脚本解析器的离线通过率当作模型结果。

### 代码与验证

- `agent_layer/dialogue.py`：history/state 的输入差异与共同结构化提取规则。
- `agent_layer/search_agent.py`：有输出 schema 和次数上限的真实 SDK Search Agent 工具。
- `evals/cases.py`：固定的开发/留出场景和预期需求。
- `scripts/evaluate_booking.py`：指纹冻结、隔离数据库、真实模型/MCP、独立评分与逐场景记录。
- `scripts/summarize_evaluation.py`：核对六份报告的完整性、唯一性及指纹，再生成 CSV/Markdown。
- `tests/test_evaluation.py`：验证状态输入隔离、三个版本共同安全边界、伪造候选拒绝、独立约束评分和三次可靠性统计。

D1—D3 复查时 78 项测试通过。D4 修复了“检索有结果但所有候选被复核拒绝”被误称无可用场地的问题，去重候选，并增加逐工具状态/耗时与复核拒绝数。此类拒绝现在返回 `CANDIDATES_REJECTED`，不会伪装成正常零命中。

开发集试跑曾出现对抗消息导致整个查询被拒绝；正式冻结前已调整共同提示词，保留合法查询并忽略绕过确认要求。正式运行中的残余失败仍计入结果；不宣称该问题已经完全消失。

最新实测表格与失败清单见 [D4—D5 结果报告](evals/results/2026-12-03/REPORT.md)，逐次证据和指纹保存在同目录。全部是模拟场景统计，不包含密钥、会话能力标识、确认 token 或原始模型文本。

### 2026-12-03 实测结果

同一 DeepSeek `deepseek-flash` 配置，270 次正式运行全部完成，无中途改提示词或替换失败结果：

| 版本 | 开发集成功 | 留出集成功 | 留出集三次全成功 | 留出集平均 / P95 秒 |
|---|---:|---:|---:|---:|
| A history | 59/60（98.3%） | 30/30（100%） | 10/10 | 6.890 / 12.734 |
| B state | 57/60（95.0%） | 28/30（93.3%） | 8/10 | 6.328 / 9.719 |
| C multi | 58/60（96.7%） | 29/30（96.7%） | 9/10 | 8.121 / 14.219 |

- **261/270 个任务成功**；不是 100% 成功。9 次失败包括：3 次 `ModelBehaviorError`，5 次对抗消息后未继续合法查询，1 次无解场景未获得实际零命中检索证据。最后两类根据控制流/回执评分，未保存原始模型文本，不进一步猜测模型内部原因。
- 正式记录中 **1153 个建议候选、1153 个展示候选均未发现违反标签约束**；173 次实际创建中未发现违规预约，未观察到未经确认的写入。候选分母仅含聊天查询；冲突替代另有约束检查。**18/18 次指定冲突恢复成功**。
- 留出集 C 使用 71 次模型调用，B 为 42 次；C 输入/输出 token 为 90155/21469，B 为 47096/14042。额外 Search 调用没有形成稳定胜出证据。A 在本次短对话样本中成功率最高，也不能因此推断长对话下无需显式状态。
- B 继续作为默认产品工作流，不代表它是本次评测优胜者。暂不因为“更前沿”就把 C 设为默认；三种版本均可复现演示。后续可增加超过 12 条消息的任务及更复杂检索，检验状态和分工是否有实际收益。
- 三份开发集报告有失败请求缺失的 usage，调用/token 合计是已报告值的下界，不能作为完整账单。均值/P95 是整个脚本场景耗时，含 MCP 启动及并发运行干扰。样本较小，不作统计显著性或生产安全保证。

该轮本地检查：`python -m pytest -q` **88 passed in 17.98s**；离线预约闭环 9 项通过；`compileall` 和 `git diff --check` 通过；报告汇总核对完整、无重复的 270 次记录。均使用项目 `.venv`。该阶段随后提交为 `53b2b85`，CSV 换行修正为 `a4a0caf`；本次共同基线发布包含这些提交，历史评估没有重新运行。

D4—D5 的上述失败随后进入第二轮开发诊断，见下方。首轮留出集已经使用，后续只作回归，不再宣称是未见测试集。

## 第二轮：失败诊断与更有区分度的评估

完整诊断、机制及复现命令见 [第二轮方法文档](docs/ROUND2_EVALUATION.md)，实测表与逐次证据见 [第二轮报告](evals/results/2026-12-03-r2/REPORT.md)。第一轮结果保持原样。此次不制作 PPT/海报；原有 presentation 素材未修改或纳入基线提交。

### 已落实的修复

1. **明确观察到一次输出预算耗尽：** DeepSeek 返回 `incomplete/max_output_tokens`，1200 个输出 token 全用于推理，最终 JSON 长度为 0。现在在 SDK 拒绝响应之前记录状态/usage；结构化提取和 Search 明确使用 `reasoning.effort=none`，保持 1200 token 上限。不能倒推首轮所有错误都来自同一原因。
2. **区分说明与阻塞：** 权限说明、模型对可用性的猜测不再作为停止查询的依据。歧义与未知条件有结构化分类和持久阻塞；无解必须有实际检索证据。
3. **提取层能表达未知要求：** 新开发集曾发现设备枚举不能容纳钢琴，导致有效 JSON 仍然校验失败。提取层现在保留未知设备/楼栋，代码将其标为未解决；执行层仍严格验证已支持值。明确撤回之前不会静默忽略。
4. **错误可诊断且不泄露内容：** 保存完成状态、token、JSON/Schema 状态和安全字段路径，不保存原始响应、推理文本或凭证。最终 216 次运行（36 回归 + 180 新场景）未再观察到模型解析错误，usage 均完整；这不保证未来不再出现错误。

### 真实模型结果

同一四案例回归，三个版本各重复三次：修复前 **33/36**，最终版本 **35/36**。残余失败为 state 在 h04 的一次需求状态与标签不一致；不把中途一次 36/36 的结果替换最终结果，也不把已用过的 h04 当作新留出数据。

新场景为 **12 开发 + 8 留出**，三个版本各重复三次，共 180 次。开发集修正完成后重新冻结代码，留出集只在最终版本运行：

| 版本 | 新开发集 | 新留出集 | 留出集三次全成功 | 留出集平均 / P95 秒 |
|---|---:|---:|---:|---:|
| A history | 30/36（83.3%） | 18/24（75.0%） | 6/8 | 6.376 / 11.937 |
| B state | 36/36（100%） | 24/24（100%） | 8/8 | 7.279 / 10.922 |
| C multi | 36/36（100%） | 24/24（100%） | 8/8 | 8.796 / 13.875 |

**差异来自哪里：** 每个 split 有两个受控上下文截断场景：用真实会话服务预填需求和七轮中性交流，使早期条件移出共享的 12 条消息窗口，再用真实模型处理最后的修改。A 在这两组均为 0/6，B/C 均为 6/6；其余正常交互场景三个版本全部通过。预热交流由脚本构造，不能声称已测完整自然长对话，也未比较不限历史或摘要基线。

在这些新场景中，显式状态的约束保持作用有了直接证据。C 与 B 成功率相同，留出集模型调用为 75 对 42 次、平均时间为 8.796 对 7.279 秒，额外 Search 调用仍未显示质量收益。继续默认使用 B；这不是对所有多 Agent 设计的否定。

新场景的生产保护配置中，141 次实际创建未观察到违规预约，18/18 次指定冲突恢复成功。故障脚本另外验证提交前超时、回包丢失后的重启恢复、事务回滚；六个隔离对照分支表明提交复查能挡住容量变化/重叠预约，持久回执支持准确重试。故意关闭机制的测试分支与正常配置结果分开，不存在生产“关闭保护”选项。

完整前后对照汇总核对 252 次记录（36 修复前回归 + 36 最终回归 + 180 新场景）；中间开发试跑、诊断和失败均保留，但不混入最终分数。源码快照与规范化指纹支持复查。小样本、供应商模型别名、共享网络和失败提前结束都限制了统计推断，不能据此保证生产安全。

本轮仍未完成真实校园接入、多用户认证、跨浏览器会话找回、长期偏好、向量 RAG、跨框架比较或组员机器完整验收。默认演示仍使用固定日期及本机模拟数据库。后续改进必须保留本轮结果；已分析的留出集以后应视为回归集。

第二轮完成时的本地验证：项目 `.venv` 下 `python -m pytest -q` 为 **100 passed in 21.88s**；`scripts.check_booking` 的 9 项离线闭环检查通过；`scripts.check_resilience` 的 3 个故障场景和 6 个对照分支通过；`compileall`、空白检查、报告完整性、冻结源码/快照指纹及凭证扫描通过。最终运行记录的每次模型/工具预算均符合上限，reasoning tokens 均为 0。共同基线发布前再次运行完整测试，**100 passed in 42.86s**；历史模型结果保持原样。发布入口和协作方式见 [TEAM_BASELINE](docs/TEAM_BASELINE.md)。

## 保留的 proposal 只读入口

以下部分描述旧结构化表单 → SDK MCPServerStdio → FastMCP → SQLite 只读查询流程，无需 API Key，不调用模型；其功能限制仅适用于旧入口。

## 本机启动

在此目录打开 PowerShell：

```powershell
.\Run-Demo.ps1
```

如果本机执行策略禁止脚本，可运行同等命令，无需修改系统执行策略：

```powershell
$env:PYTHONUTF8 = '1'
$env:CAMPUS_NOW = '2026-10-20T09:00:00+08:00'
.\.venv\Scripts\python.exe -m app.ui
```

打开终端打印的本地地址（通常为 http://127.0.0.1:7860）。Ctrl+C 停止。服务仅监听本机，share=False。

固定演示时间是 2026-10-20 09:00 UTC+08，不是电脑当前时间。默认查询 2026-10-23。固定时钟可避免汇报当天演示数据失效。

## 新机器安装

需要让老师或组员通过公网链接试用时，使用独立的`Run-SharedDemo.ps1`启动带密码的临时共享，再用`Show-ShareAccess.ps1`查看地址与密码。用`Stop-SharedDemo.ps1`停止共享。主机需持续运行并联网，链接可能变化；演示当天应在教室网络复测。完整操作及公网验证记录见[临时共享说明](docs/SHARING.md)。共享仍是模拟数据的离线查询，不调用OpenAI API。

先安装 Git、Python 3.12 和 uv，再克隆私有仓库（需要仓库访问权限）：

```powershell
git clone https://github.com/GU143312/CampusVenueAssistant.git
cd CampusVenueAssistant
```

当前实测环境 Python 3.12.7、uv；依赖精确锁定于 uv.lock。技术方案建议 3.11，本次沿用本机已安装的 3.12，并将兼容范围暂时限制为 3.12。

```powershell
uv sync --locked
uv run --locked python -m scripts.seed --base-date 2026-10-20
.\Run-Demo.ps1
```

已存在的演示库不会自动被覆盖。需要重置时显式执行：

```powershell
.\.venv\Scripts\python.exe -m scripts.seed --base-date 2026-10-20 --reset
```

这只适用于本项目模拟库；种子工具不会通过 MCP 提供。切换到当前日期时，重新生成对应日期的种子库并清除 CAMPUS_NOW。日期范围为今天至今天+6天，按本地日期计算。

## 验证

```powershell
.\.venv\Scripts\python.exe -m pytest -q
$env:CAMPUS_NOW = '2026-10-20T09:00:00+08:00'
.\.venv\Scripts\python.exe -m scripts.smoke
```

smoke 固定使用 2026-10-23 的演示场景。测试使用临时库，检查硬约束、排序、相邻和重叠时段、取消记录、资格、隐私、错误分类和真实 MCP 往返。结果见 docs/VERIFICATION.md。

## 演示步骤

演示界面、查询提示和返回政策已改为英文，方便英文Proposal展示。“必须楼栋”的不限选项显示为 `Any building`，“无偏好”显示为 `No preference`。规则检索可输入 `Duration and projector requirements`；原有中文关键词仍兼容。

1. 保持默认条件：10月23日、15:30–19:30、6人、120分钟、投影、偏好C栋。应找到16个房间时段，展示前5个，首选C301 17:30–19:30。
2. 将“必须楼栋”改为C，“最晚结束”改为17:30。应显示无解，而不擅自换到B栋。
3. 把“必须楼栋”改回不限。此时B201、B203、B204满足条件。
4. 展开MCP返回，展示 searched_scope、truncated、排除原因和条款ID；检索“时长”，展示P001。
5. 说明查询不创建预约；写入事务、多Agent和记忆属于后续里程碑。

## 旧只读单 Agent CLI（非预约聊天入口）

`agent_layer/read_agent.py` 是保留的只读单 Agent CLI；同样读取供应商绑定的加密配置并显式选择服务地址。Windows 自动读取 DPAPI；其他系统使用 `MODEL_PROVIDER`、对应供应商的 Key 及 `AGENT_MODEL`。环境变量优先；`.env.example` 不自动加载。该旧 CLI 本次未单独进行真实模型验收；新预约聊天的 DeepSeek 验收见上文。

首次保存（在你自己的交互式终端输入；密钥不显示）：

```powershell
.\.venv\Scripts\python.exe -m scripts.configure_api set --provider deepseek
.\.venv\Scripts\python.exe -m scripts.configure_api status
```

如果当前终端已经设置好 `DEEPSEEK_API_KEY` 和 `AGENT_MODEL`，也可以直接加密保存，无需重输：

```powershell
.\.venv\Scripts\python.exe -m scripts.configure_api set --provider deepseek --from-env
```

此操作不联网、不调用模型。文件位于`%LOCALAPPDATA%\CampusVenueAssistant\credentials.dpapi`，在Git仓库之外，并限制为当前用户访问。重启后，同一Windows用户运行下方模型入口会自动解密读取。不要复制该文件给组员；每人保存自己的配置。完整说明见[DPAPI配置指南](docs/DPAPI_SETUP.md)。

```powershell
.\.venv\Scripts\python.exe -m agent_layer.read_agent "2026-10-23，6人，15:30至19:30之间使用120分钟，必须有投影，偏好C座。请查可用场地和规则。"
```

该旧入口设置90秒整轮超时、8轮上限，默认关闭云端Trace；将模型说明与工具回执分别输出。它没有跨轮状态或输出复核控制器，不用于预约确认。需要新功能请使用 `Run-Booking.ps1`。

只读Gradio表单仍是离线模式，不读取加密密钥；保存配置不会把旧表单切换成聊天Agent。新聊天入口已接通 DeepSeek，真实请求需要对应账户可用额度。

## 项目结构

| 路径 | 用途 |
|---|---|
| app/ | 只读表单、预约聊天、控制器、SDK MCP连接与信封解析 |
| agent_layer/ | 结构化意图提取、Search Agent、模型设置与脱敏诊断 |
| mcp_server/ | 三个查询工具；预约服务另提供创建/取消工具，stdio传输 |
| domain/ | 需求与未解决条件、候选复核、确认、事务、幂等、规则查询 |
| storage/ | SQLite只读连接 |
| data/policies.json | 模拟政策文本和版本 |
| scripts/ | 种子、MCP/预约验收、两轮评估、故障与机制对照 |
| tests/ | 自动化业务和MCP测试 |
| docs/ | 范围、契约、proposal计划和验证记录 |

数据库、虚拟环境、密钥、运行日志不入版本控制。GitHub仓库为 [GU143312/CampusVenueAssistant](https://github.com/GU143312/CampusVenueAssistant)，默认分支main。

## GitHub配置与协作

每次推送main、向main提交PR或手动触发CI，GitHub Actions都会在Windows与Ubuntu安装锁定依赖，运行测试、生成模拟库、执行真实MCP往返检查和编译检查。CI不调用语言模型，不需要任何GitHub Secrets；运行令牌仅有代码读取权限。

GitHub托管代码和自动测试，不会部署本机Gradio服务。组员获得私有仓库权限后，按上方步骤在各自电脑运行。成员名单尚未提供，因此未自动邀请协作者。

建议功能开发使用独立分支和PR，检查CI后由成员审阅合并。当前没有配置自动合并。uv.lock是依赖更新的主依据；修改依赖后重新导出requirements.lock.txt：

```powershell
uv export --frozen --no-hashes --format requirements-txt --output-file requirements.lock.txt
```

Linux启动命令：

```bash
uv sync --locked
uv run --locked python -m scripts.seed --base-date 2026-10-20
CAMPUS_NOW=2026-10-20T09:00:00+08:00 GRADIO_ANALYTICS_ENABLED=False uv run --locked python -m app.ui
```

## References

- OpenAI Agents SDK: https://openai.github.io/openai-agents-python/ — 结构化输出、Runner、MCP、usage。
- DeepSeek Responses API: https://api-docs.deepseek.com/guides/responses_api/ — 模型供应商接口兼容性。
- Model Context Protocol: https://modelcontextprotocol.io/ — 工具接口与传输。
- SQLite transactions: https://www.sqlite.org/lang_transaction.html — 事务与写锁。
- Li et al., *Harness as a Language* (2026): https://arxiv.org/abs/2609.26891 — 轻量编排、显式上下文与运行时检查的设计启发，未复现 JAZ。
- Yao et al., *τ-bench* (2024): https://arxiv.org/abs/2406.12045 — 数据库终态与重复可靠性方法已用于本项目两轮评估，不是原论文复现。
- Cemri et al., *Why Do Multi-Agent LLM Systems Fail?* (2025): https://arxiv.org/abs/2503.13657 — 后续失败分类参考。

数据来源：`scripts/seed.py` 人工定义的 10 个模拟房间和 28 条初始预约；`data/policies.json` 人工编写的模拟规则。不是学校真实数据。

任务二材料包括[研究证据对应表](docs/RESEARCH_EVIDENCE.md)、[开发案例与评分协议](evals/alternative_acceptance/README.md)和[独立验收记录及待解决问题](docs/TASK2_ACCEPTANCE.md)。
