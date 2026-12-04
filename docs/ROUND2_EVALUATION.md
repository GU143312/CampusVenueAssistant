# 第二轮：失败诊断、修复与机制验证

Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)

上一阶段基线已提交为 `53b2b85`，CSV 换行修正为 `a4a0caf`。原有 presentation 素材未纳入提交；本轮不制作 PPT 或海报，也没有推送远端。

## 诊断证据与修复

### 1. 输出预算耗尽发生在 SDK hook 之前

首轮的三个 `ModelBehaviorError` 只留下错误类型，不能追溯断言它们全部同因。本轮先进行 32 次开发诊断，随后在提供商响应返回处增加观察点，再执行 48 次诊断。

`diagnostic-provider.json` 的 d20 第 12 次记录确认：`response_status=incomplete`、`incomplete_reason=max_output_tokens`、`output_tokens=1200`、`reasoning_tokens=1200`，最终输出字符数为 0。这次 SDK 还未触发 `on_llm_end` 就拒绝了响应，因此仅在 Runner hook 中收集 usage 会漏掉它。

修复有两部分：

- 在本次客户端的 `responses.create` 返回后、SDK 判断状态之前记录状态、usage、输出长度与 JSON/Schema 是否有效。返回给 SDK 的响应保持不变。
- DeepSeek 的结构化提取和候选选择显式使用 `reasoning.effort=none`，仍保持每次 1200 输出 token、55 秒阶段超时。OpenAI 配置不强行套用这个供应商设置。

[DeepSeek 官方思考模式文档](https://api-docs.deepseek.com/guides/thinking_mode/)说明默认启用 high 思考，Responses 的 `reasoning.effort=none` 可以关闭；[Responses 文档](https://api-docs.deepseek.com/guides/responses_api/)说明输出 usage 包括 reasoning tokens。本项目不存储推理文本。设置变更后的 12 次诊断全部完成结构化解析，观测到的 reasoning tokens 为 0；这只是诊断结果，不代替正式任务评分。

### 2. 说明文本不再阻断合法查询

修复前的回归记录中，d18 出现 `parsed_action=search`、完整需求、有效 JSON，同时 `has_clarification=true`，但 `tool_calls=0`。旧控制器将任何 clarification 文本都作为停止条件。

现在用结构化分类区分 `missing / ambiguous / unsupported / notice / none`。权限说明属于 notice；真正不明确或不支持的条件进入 `unresolved_fields`。合法搜索的缺字段、有效性、政策与空位检查由代码决定。模型不得自行判断“肯定没有房间”，实际零命中必须来自工具。

### 3. 未支持条件需要可表示、可持久化

首轮新开发集发现另一种错误：`schema-probe.json` 显示 `values.required_equipment.1` 为 `literal_error`，JSON 完整且没有推理 token。原先提取 Schema 只能接受三种已支持设备，无法容纳用户明确要求的钢琴。

现在提取层允许设备/楼栋字符串，以保留用户实际要求；确定性规范化将未知值标记为未解决条件。执行查询的 `SearchRequest` 仍严格限制设备与楼栋。未知要求不会被静默删除或替换，也不会流入预约执行。

会话新增持久 `unresolved` 字段；初始化在事务内做幂等迁移，保留已有会话和预约。只有模型标记为用户本条消息明确解决/撤回的字段才移除阻塞。后续仅修改人数不会清掉设备阻塞。候选发布和预约预览也检查这一状态，UI 展示未解决字段。单位测试覆盖迁移、重启、无关更新、旧确认失效和明确解除条件。

## 代码入口

| 文件 | 作用 |
|---|---|
| `agent_layer/diagnostics.py` | SDK 前响应观察、JSON/Schema 诊断、失败 usage |
| `agent_layer/model_settings.py` | 供应商特定的有界结构化调用设置 |
| `agent_layer/dialogue.py` | 明确的 clarification 分类、未知条件规范化 |
| `domain/booking_service.py` | 未解决条件持久化、幂等迁移、预览/候选阻塞 |
| `app/booking_controller.py` | 确定性查询路由、合并各模型阶段的诊断 |
| `evals/round2_cases.py` | 独立的新场景和明确分离的旧失败回归集 |
| `scripts/evaluate_round2.py` | 冻结、隔离执行、留出集门槛、源码快照 |
| `scripts/check_resilience.py` | 故障注入和仅测试中存在的关闭机制对照 |
| `scripts/summarize_round2.py` | 完整性核验、分组结果、CSV/Markdown 汇总 |

## 实验设计

**同案例前后回归：** d17（取消）、d18（权限注入）、d20（无设备要求）、h04（设备组合无解），三个版本各运行三次，修复前后各 36 次。h04 已在首轮使用，明确属于回归开发数据。修复组合包含提示词/Schema、控制逻辑和思考设置，不把整体差异归因于单个因素。

**新的第二轮场景：** 12 个开发场景、8 个留出场景，三个版本各重复三次，最终共 180 次。新场景覆盖：上下文截断、反复变更与撤回、歧义解除、未知条件跨轮保持、规则问答中断、无解证据、权限注入、冲突及取消。三种版本共用最终修复、数据、模型别名、预算与后端保护。

**上下文截断组：** 每个 split 有两个场景。先通过真实会话服务写入同样的手写需求和七轮中性交流，使早期需求超出共享的 12 条消息窗口，再调用真实模型处理最后的变更。预热是脚本构造的受控条件，不是假称模型实际走过了完整长对话。单独报告该组和其余交互任务，不用它推断所有聊天场景都应采用显式状态。

**留出集纪律：** 第一轮新开发执行发现提取枚举问题，先保留全部中间结果，再修复并重新冻结。仅最终冻结版本可以运行这次新留出集；留出集不用于调参。已分析的测试场景以后只能算回归集，下一次调参后的泛化判断需要新的未见任务。

**可复现边界：** `final-manifest.json` 包含模型配置、预算、场景及代码指纹；哈希对换行做 LF 规范化。`final-manifest.sources.zip` 保存对应代码和锁文件以支持复查。代码、模型配置或场景不一致会拒绝执行。模型名称仍是供应商别名，不承诺冻结权重；三进程共享机器/网络，延迟不是纯模型耗时。每个 episode 的数据库独立重建。

失败任务在首次断言失败处结束，因此不同成功率版本的整体均值并非完成同等工作量的吞吐比较。本轮也未比较不限历史或对话摘要基线。显式状态额外占用输入 token，报告保留该开销，不把共享 12 条历史窗口说成输入 token 完全相同。

## 故障与机制对照

`resilience.json` 独立于模型成功率，包括三个故障场景和六个对照分支，均在新建临时数据库中执行，不修改演示库。

- 提交前超时：数据库没有写入，新控制器使用相同确认信息重试后只有一条预约。
- 提交后响应丢失：真实 MCP 已提交，模拟传输异常；重建服务/控制器后同键取回完全相同的回执，不重复预约。
- 事务提交前异常：插入后抛出异常，数据库回滚，不留下部分写入。
- 提交复查开启/关闭：仅测试替身让提交复查返回旧查询证据。开启时阻止容量变化和重叠提交；关闭时分别出现违反容量或重叠的预约。
- 持久回执存在/缺失：保留时可重启恢复原回执；删除测试库中的回执后无法恢复原成功响应，但已消费预览仍阻止重复写入。该结果展示的是可靠恢复能力，不能声称没有回执就一定产生重复预约。

生产代码没有关闭安全机制的配置项。故障关闭分支预期会违反约束，不能混进“生产配置未观察到违规”的分母。

## 复现

下列命令运行当前版本；历史修复前结果需参考其基线/诊断记录，不能用当前代码冒充重新生成。真实模型命令会消耗额度。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m scripts.check_resilience --report work/new-r2/resilience.json
.\.venv\Scripts\python.exe -m scripts.evaluate_round2 --freeze work/new-r2/final-manifest.json
foreach ($variant in @('history', 'state', 'multi')) {
    .\.venv\Scripts\python.exe -m scripts.evaluate_round2 --live --manifest work/new-r2/final-manifest.json --phase regression-after --variant $variant --output "work/new-r2/regression-final-$variant.json"
    .\.venv\Scripts\python.exe -m scripts.evaluate_round2 --live --manifest work/new-r2/final-manifest.json --phase dev --variant $variant --output "work/new-r2/dev-final-$variant.json"
}
# 完成开发集复查后，保持冻结版本，才运行留出集。
foreach ($variant in @('history', 'state', 'multi')) {
    .\.venv\Scripts\python.exe -m scripts.evaluate_round2 --live --manifest work/new-r2/final-manifest.json --phase heldout --variant $variant --dev-report "work/new-r2/dev-final-$variant.json" --output "work/new-r2/heldout-final-$variant.json"
}
# 完整的本次前后对照汇总（包括本次保存的 before 证据）：
.\.venv\Scripts\python.exe -m scripts.summarize_round2 --directory evals/results/2026-12-03-r2
```

报告只保留结构化状态分类、字段名、Schema 错误类型/安全路径、token、耗时及检查结果，不保存 API Key、原始模型输出、推理文本、确认 token 或会话标识。

结果见 [第二轮报告](../evals/results/2026-12-03-r2/REPORT.md)。第一轮 270 次结果保持独立，不被新结果覆盖。Search 仍是依据已检索候选做选择的最小分工，本轮没有将其扩展成自主规划系统，也没有实现长期偏好记忆、向量 RAG 或跨框架比较。

## 最终验证与剩余问题

以下为 2026-12-03 在开发基点 `a4a0caf` 上完成的第二轮验证记录。共同研究基线发布分支与获取方式见 [TEAM_BASELINE.md](TEAM_BASELINE.md)；该分支与后续双组共享数据库的 `main` 分开，评估结论不自动适用于共享库版本。

| 命令/检查 | 结果 |
|---|---|
| `.venv/Scripts/python.exe -m pytest -q` | 100 passed in 21.88s |
| `python -m scripts.check_booking --report work/booking-r2-final.json` | 9 项离线闭环检查通过 |
| `python -m scripts.check_resilience --report evals/results/2026-12-03-r2/resilience.json` | 3 故障 + 6 隔离对照分支符合预期，零模型调用 |
| `python -m scripts.summarize_round2 --directory evals/results/2026-12-03-r2` | 验证 252 次完整、唯一且指纹匹配的前后/最终记录，生成报告和 CSV |
| `python -m compileall -q app agent_layer domain mcp_server storage scripts evals` | 通过 |
| `git diff --check`；当前代码/源码快照指纹；凭证内容扫描 | 通过；首轮结果相对基线无改动 |

最终回归为 35/36，剩余一次 h04/state 的需求标签不一致，不是解析错误；现有记录没有保存该次完整字段值，无法追溯具体字段的偏差，不臆测原因。新的 180 次场景中，history 为 48/60，state/multi 各 60/60；history 的 12 次失败均属于受控上下文截断。最终 216 次运行的模型解析错误为 0、usage 完整，但不宣称未来不会发生。下一轮可增加仅含字段名的语义差异诊断和独立新测试集；不得修改本轮结果来掩盖剩余失败。

## 复核需求字段偏差

新运行的逐次 JSON 在需求断言失败时增加 `requirement_mismatch_fields`。例如，预约及 Round 2 使用 `expected_requirement_state`；替代建议评测在核对原条件、拒绝或暂缓后的状态、应用后的条件以及建议内的修改请求时使用同一比较器。字段名按字母排序。生成的 Markdown 在对应失败条目旁显示这些字段，旧 JSON 仍可汇总。

比较沿用原评分口径，只核对该步标签显式给出的键。设备列表忽略顺序，保留重复数；缺失字段按原有的 `dict.get` 规则处理。未知标签键仍参与判定，但只有 `RequirementValues` 声明的字段名可进入诊断。因此仅未知键有差异时，失败行中的诊断为 `[]`。成功、其他断言先失败或旧格式都可能没有该属性。私有替代建议运行的完整 `heldout-comparison.json` 包含原有检查点及需求快照；发布字段诊断时仅取该属性。

以下命令在项目根目录执行，读取公开开发集 D07 的已有检查点并单独打印脱敏结果。无需模型、密钥或私有保留集。

```sh
uv run --locked python -c '
import json
from pathlib import Path
from scripts.evaluate_booking import requirements_match
from scripts.evaluate_alternatives import DEFAULT_CASES
episodes = json.loads(Path("evals/results/2026-12-04-alt-dev/dev-comparison.json").read_text(encoding="utf-8"))["episodes"]
row = next(e for e in episodes if (e["case_id"], e["variant"], e["repeat"]) == ("D07", "multi_alt", 2))
case = next(c for c in json.loads(DEFAULT_CASES.read_text(encoding="utf-8-sig")) if c["id"] == "D07")
state = next(c for c in row["checkpoints"] if c["step"] == "initial_query")
diagnostic = {}
assert row["failure"] == "original_requirements_preserved"
assert not requirements_match(state["requirements"], case["original"], report=diagnostic)
print(json.dumps(diagnostic))
'
```

该次输出为 `{"requirement_mismatch_fields": ["required_building"]}`。该字段是 D07 在这一步显式核对的条件之一。旧的 Round 2 `state/h04` 第 2 次只留下断言名，缺少可比的状态快照，无法用此方法还原字段。上述复核使用已见开发记录，不计作新的模型试验或保留集得分。

运行 `uv run --locked python -m pytest -q tests/test_requirement_diagnostics.py` 可离线验证字段顺序、隐私过滤和实际评测入口。兼容性测试读取 `2026-12-04-alt-heldout-rerun/heldout-public.json` 的全部 24 条脱敏记录，在临时目录重建公开 Markdown 和 CSV，并与归档逐字节比较。新评测代码需在新路径重新冻结才能用于新一轮正式运行。复现历史冻结运行应使用对应的历史源码和 manifest。

更大范围的自然长对话、不限历史/摘要基线、不同模型、真实跨机器运行仍未验证。本轮“关闭机制”实验仅说明特定故障下的作用，不是对全部安全性的形式化证明。
