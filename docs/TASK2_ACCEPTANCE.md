# 条件调整建议的独立验收记录

2026-12-04。共同基线为 `1da83223c0bf7d827b243976984a586bc05c6ae6`。本次完成了案例标签核验和本机共同基线验收。任务一新增能力的两组对照尚未开跑。

## 已实测的项目

| 检查 | 方法与结果 |
|---|---|
| 安装 | Windows 11（10.0.26200），uv 0.11.6，CPython 3.12.12。在新环境按仓库 uv.lock 安装 81 个包，包括 openai-agents 0.24.0、mcp 1.30.0、gradio 6.30.0。 |
| 基线回归 | 独立环境中运行完整 pytest，100 项通过，用时 41.51 秒。 |
| 启动 | 用临时库和固定时钟启动预约 UI。首次受限环境探测超时。本机重试后，127.0.0.1:17862 的 /config 返回 HTTP 200，并包含确认控件。验收完毕已停止服务。 |
| 预约与取消 | 用脚本解析器驱动控制器，实际启动 MCP 并写入临时 SQLite。9 项检查通过，包括旧确认拒绝、抢占冲突后无自动写入、重新确认、幂等重试与取消。[原始结果](../evals/alternative_acceptance/baseline-smoke.json)记录了检查项和聊天回合的调用情况。 |
| 题目标签 | 分别对 8 个开发例和 4 个私有保留例运行查询预检。原始条件均为合法零命中；有见证修改的查询均有实际候选；无可行修改的容量案例在全开放时间和不限楼栋下仍为零。这里只检验数据条件，故障注入与用户事件属于正式交互测试。 |
| 历史证据 | 逐次记录复核第二轮留出的任务成功数，history 为 18/24，state 和 multi 均为 24/24。旧结果及 manifest 保持原样。 |

安装及复查命令（项目根目录，PowerShell）：

```powershell
$env:UV_PROJECT_ENVIRONMENT = 'work/task2-env'
uv sync --locked --dev
$py = 'work/task2-env/Scripts/python.exe'
& $py -m pytest -q
& $py -m evals.alternative_acceptance.preflight
& $py -m scripts.check_booking --report work/task2-smoke-local.json
```

UI 可用新的临时库复查：设置 CAMPUS_DB 为新的 SQLite 文件路径，CAMPUS_NOW 为 `2026-12-03T09:00:00+08:00`、BOOKING_PORT 为可用端口，依次运行 `python -m scripts.init_booking --base-date 2026-12-03` 和 `python -m app.booking_ui`。预约→取消由独立控制器脚本完成，本次没有浏览器点按或真实模型交互，也没有第二台机器的验收结果。

## 正式对照的状态

| 实现 | 开发已执行 / 计划 | 保留已执行 / 计划 | 成功率、可行性、越权、恢复、延迟、调用和 token |
|---|---:|---:|---|
| 单 Coordinator，具备调整建议能力 | 0 / 24 | 0 / 12 | 未测 |
| Coordinator 委派 Search，具备相同能力与权限 | 0 / 24 | 0 / 12 | 未测 |

两组共计划 72 次。远端核对时仅有 main、codex/align-shared-workflows 和 codex/round2-baseline。共同基线的 Search 只处理已有候选，缺少可供独立执行的两套新实现及冻结预算。[评分协议](../evals/alternative_acceptance/README.md)给出逐步断言和分母；正式运行须新建结果目录，不能把预检或旧 B/C 数字填入本表。

## 发现的问题与处理

1. 任务一交付时需提供两套实现的提交号、相同预算与权限配置、选择建议接口及只读查询证据。验收方随后在各自隔离的库里运行同一组案例。
2. 最终回归 state/h04 第 2 次发生需求语义偏差。现有断言没有给出差异字段，不能据此确定根因。保留失败，后续仅记录字段名并将该例作为已见回归。
3. 保留集已单独保存，公开材料只含类别、口径及文件指纹。只有本机持有原件，远端克隆不能复原它。技术版本和预算冻结后由保管方核验指纹并执行。
