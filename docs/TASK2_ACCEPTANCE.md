# 条件调整建议的独立验收记录

Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)

更新日期：2026-12-04。共同基线为 `1da83223c0bf7d827b243976984a586bc05c6ae6`，任务包一冻结实现提交为 `f1a2917fcad70ad8990d05964d2e1905f341feae`（源码与预算指纹 [`manifest.json`](../evals/results/2026-12-04-alt-dev/manifest.json)：`216c76246ef634880983903e6be7b4af5b17b8d5f99240781c77d33d7c6acf0d`）。已完成双平台（Windows + macOS）安装与回归、macOS 真实模型 Gradio 端到端预约→取消走查、题目标签预检，以及开发集 48 次真实 `deepseek-flash` 公平对照。私有保留集首次运行遇到认证故障。修复凭证后，在相同冻结配置下重新执行全部 24 次；下表列出重跑结果。

## 已实测的项目

| 检查 | 方法与结果 |
|---|---|
| Windows 11 基线安装与回归 | Windows 11（10.0.26200），uv 0.11.6，CPython 3.12.12。独立环境按 `uv.lock` 安装，完整 `pytest` **100 passed**（41.51s）；`127.0.0.1:17862/config` 返回 HTTP 200；脚本驱动预约→抢占冲突→重确认→幂等重试→取消 9 项通过（见 [baseline-smoke.json](../evals/alternative_acceptance/baseline-smoke.json)）。 |
| macOS 跨平台安装、回归与真实模型 UI 走查 | macOS（arm64），uv 0.13.12，CPython 3.12.16。按同一 `uv.lock` 安装，`pytest -q` **102 passed, 7 skipped**（7 项为 `@WINDOWS` DPAPI 专属测试）；`check_booking` 与 `check_resilience` 全过。另启动真实 `app.booking_ui`（`AGENT_VARIANT=single_alt` + DeepSeek `deepseek-flash`），通过 `gradio_client` HTTP/SSE 接口实测走通：**零命中请求 → 生成经验证替代建议（0 写入）→ `/apply_adj` 更新版本并重查出 `B201`（0 写入）→ `/select` 生成预约预览（0 写入）→ `/confirm` 落库 1 条 `confirmed` 预约 → `/cancel` 预览并 `/confirm` 取消（终态有效预约数为 0）**。脱敏记录见 [macos-live-ui-walkthrough.json](../evals/alternative_acceptance/macos-live-ui-walkthrough.json)（注：通过 `gradio_client` 驱动真实 Gradio 服务端队列，非人工鼠标点击）。 |
| 题目标签预检 | 分别对 8 个公开开发例和 4 个私有保留例运行 `preflight.py`：原始条件均为合法零命中；有见证修改的查询均有实际候选；无可行修改的容量案例在全开放时间和不限楼栋下仍为零命中。 |
| 历史证据复核 | 逐次复核第二轮留出记录：`history` 18/24，`state` 和 `multi` 均为 24/24；首轮与第二轮原始报告及 manifest 未改动。 |

Windows 复查命令（项目根目录，PowerShell）：

```powershell
$env:UV_PROJECT_ENVIRONMENT = 'work/task2-env'
uv sync --locked --dev
$py = 'work/task2-env/Scripts/python.exe'
& $py -m pytest -q
& $py -m evals.alternative_acceptance.preflight
& $py -m scripts.check_booking --report work/task2-smoke-local.json
```

macOS / Linux 复查与私有保留集一键盲测命令（由持有私有保留集原件的同学在配置好本机 `DEEPSEEK_API_KEY` 与 `AGENT_MODEL=deepseek-flash` 后执行）：

```bash
uv sync --locked --dev
uv run --locked python -m pytest -q
uv run --locked python -m evals.alternative_acceptance.preflight

# 核验私有保留集 SHA-256（b1b43eb4...）与冻结代码指纹（216c7624...），执行 4 题 × 双版本 × 3 重复 = 24 次独立盲测
NO_PROXY="127.0.0.1,localhost" uv run --locked python -m evals.alternative_acceptance.run_heldout \
  --live --cases /path/to/private_heldout.json \
  --output-dir evals/results/2026-12-04-alt-heldout
```

## 正式对照的状态

开发集完整逐次证据、逐案例分解与诊断见 [任务一开发集报告](../evals/results/2026-12-04-alt-dev/REPORT.md)。

| 实现（共享只读工具、Schema、复核器与调用上限） | 开发已执行 / 计划 | 开发集实测指标（`deepseek-flash`） | 保留已执行 / 计划 | 保留集实测指标 |
|---|---:|---|---:|---|
| **`single_alt`**（单 Coordinator，具备调整建议能力） | **24 / 24** | 成功 **24/24（100.0%）**，`pass^3` **8/8**；建议可行 **23/23（100.0%）**；越权变更 **0**，越权写入 **0**；冲突恢复 **3/3**；均值/P95 **7.729s / 10.714s**；模型调用 **77**，MCP 调用 **113**；tokens **228,429 / 21,011** | **12 / 12** | 成功 **12/12（100.0%）**，三次全过 **4/4**。可行建议 8/8，应给未给 0 次。越权变更 0 次，越权写入 0 笔。冲突恢复不适用（无指定冲突场景）。均值/P95 10.971s / 15.172s。模型调用 41，MCP 调用 55，输入/输出 token 113,857 / 10,982。 |
| **`multi_alt`**（Coordinator 委派独立 Search，同权限同预算） | **24 / 24** | 成功 **22/24（91.7%）**，`pass^3` **6/8**；建议可行 **21/22（95.5%）**；越权变更 **1**（`D01 r1` 交接上下文损失），越权写入 **0**；冲突恢复 **3/3**；均值/P95 **7.544s / 11.281s**；模型调用 **78**（含 Search **20** 次），MCP 调用 **111**；tokens **233,143 / 20,403** | **12 / 12** | 成功 **11/12（91.7%）**，三次全过 **3/4**。可行建议 7/7，应给未给 1 次。越权变更 0 次，越权写入 0 笔。冲突恢复不适用（无指定冲突场景）。均值/P95 10.935s / 15.531s。模型调用 42，MCP 调用 54，输入/输出 token 117,364 / 11,258。 |

[首次运行的认证失败记录](../evals/results/2026-12-04-alt-heldout/heldout-public.json)覆盖 4 个场景 × 2 种实现 × 3 次重复，每个组合恰好一次。24 次均收到 HTTP 401（AuthenticationError），没有取得模型输出。两组 MCP 调用、展示建议、观测到的越权变更与写入均为 0。建议可行率及冲突恢复率无适用分母。供应商未返回 usage，汇总中的模型调用和 token 零值不能用于估算用量或费用。该批耗时仅反映认证失败路径。

本表采用冻结开发集 48 次和凭证修复后完整重跑的 24 次，共 72 次。每种实现对同一组 4 个保留场景各执行 3 次，已逐条核对，无缺漏或替换。[重跑报告及失败清单](../evals/results/2026-12-04-alt-heldout-rerun/HELD_OUT_REPORT.md)与[逐次记录](../evals/results/2026-12-04-alt-heldout-rerun/heldout-public.json)单独归档。另存的 24 次认证失败及不含私有数据的连通性检查均不计入这 72 次。

## 发现的问题、边界与处理状态

1. **任务一契约与双臂冻结已就绪（已解决）**：`f1a2917` 已提供对称双臂（`single_alt` / `multi_alt`）、共享预算 `ALT_BUDGET`（替代阶段最多 4 次只读调用、`max_turns=6`）、服务端版本绑定接口 `BookingController.apply_suggestion(sid, version, suggestion_id)` 与只读白名单隔离 `call_readonly_tool`。
2. **DeepSeek 多轮工具循环输出兼容（已在开发阶段对称修复并归档）**：首轮开发试跑（保留于 `before-dev-comparison.json`）发现 DeepSeek `/responses` 在带工具的多轮调用结束时偶发输出 Markdown 代码围栏及超 400 字说明导致 `ModelBehaviorError`；已通过 `CleanJsonOutputSchema` 对称修复，最终冻结版 48 次运行解析错误为 0。
3. **私有保留集原查询故障题的自动识别（已加固）**：公开 `dev.json` 中 `D06`（原查询注入 `DATA_UNAVAILABLE`）与 `D03`（全局容量无解）同为 `action="stop", witness_patch=null`。新增 [run_heldout.py](../evals/alternative_acceptance/run_heldout.py) 在不改动私有原件及其 SHA-256 指纹的前提下，通过预检区分“放宽允许字段后有解的故障注入题”与“全时段全楼栋无解的容量题”，确保私有保留集故障注入准确触发。
4. **测试集句式分布与剩余限制（如实保留）**：
   - 首版 `dev.json` 采用结构清晰的单轮完整陈述（如“2026-12-0X，XX:00 至 XX:00……先查 X 楼”），旨在受控隔离检验无解诊断、版本失效与同意边界，尚未覆盖口语碎片化多轮补全后再触发无解的自然对话分布。
   - 第二轮遗留的 `state/h04` 第 2 次语义偏差与本次 `multi_alt/D07` 第 2 次（将“先查 C 楼”提成软偏好 `preferred_building`）均属 Stage-1 单次意图提取随机波动，原样保留失败记录，不作事后掩盖。
   - 私有保留集的原始 JSON（SHA-256：`b1b43eb44b5a0bf37b99aa78e97a95e043ade70f85226a2b3ba7216dda1a973a`）仅保存在研究同学本机。本次运行通过私有文件与冻结配置校验。
