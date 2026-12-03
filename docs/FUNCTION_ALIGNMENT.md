# 两条路线的功能对齐（2026-12-03）

> 本文下方保留 `9396771` 的历史对齐记录。之后已按用户确认的 v0.2 约定构建统一混合交互；当前界面、会话持久化、插座/通勤/净时长与验证结果以 [HYBRID_IMPLEMENTATION.md](HYBRID_IMPLEMENTATION.md) 为准。下文“第一组主界面是表单”“关闭页面不恢复身份”等描述仅适用于旧入口。

本次基于远端 `main` 的 `f3688d7`，工作分支 `codex/align-shared-workflows`。第二轮研究基线仍在 `codex/round2-baseline`，其实验结果不能直接当作本次整合代码的结果。

## 共同入口与业务验收

安装两个子项目的锁定依赖后，在根目录运行 `./Run-Project.ps1`。入口为 `http://127.0.0.1:8080`，从中选择表单或对话；同一启动进程负责两个服务，Ctrl+C 关闭。也可以继续单独运行原有启动脚本。

| 用户任务 | OpenAI Agents SDK + MCP | LangChain + MCP | 对齐结果 |
| --- | --- | --- | --- |
| 说明需求 | 表单填写；普通查询不限房间，用途必选 | 多轮收集；用途未知则追问 | 相同业务字段；交互方式保留 |
| 共同示例 | 点击填入 B101 示例 | 点击共同 B101 提示 | 12月7日18:30–19:00，2人自习30分钟 |
| 查询范围 | 日期、起止、人数、时长、设备、房间、必须楼栋、偏好、出发地、电梯、时间弹性 | 对话与 MCP 接受对应字段 | 使用共同 availability 实现；展示数量和排序不要求相同 |
| 整日课表 | 表单中的课表面板和 `get_room_schedule` | 侧栏课表面板、HTTP 与 MCP | 共用 `database/room_schedule.py`；含原因，不返回身份 |
| 确认预约 | 服务端持久化待确认操作，按钮提交 | 持久化待确认操作，候选卡片提交 | 明确确认后写入；绑定用户、会话、候选 |
| 重复确认 | 返回原回执和当前记录 | 返回当前预约，拒绝更换候选 | 持久幂等键；取消后不重新占座 |
| 冲突恢复 | 自动重新查询，产生新待确认操作 | 自动重新查询，产生新令牌 | 均需用户重新确认；无方案不写入 |
| 我的预约 | 刷新列表 | 对话查看 | 只列当前演示身份的有效预约 |
| 取消 | 查看取消预览，再确认取消 | 对话提出取消，再确认 | 预览完整方案，事务取消全部分段 |
| 失效操作 | 20分钟；改条件/新预览使旧操作失效 | 默认20分钟；新需求/取消使旧操作失效 | TTL 使用真实流逝时间，预约有效性使用固定演示时钟 |
| 并发写入 | 预约及操作回执在同一写事务中完成 | 同样在写事务中复核并保存回执 | 共用座位、设备、时段规则；后段失败全部回滚 |

普通查询与对比必须明确用途。自习可以拼用余位，讨论要求独占，不能默认将未知用途当作讨论。可选 B101 示例不会再污染普通查询的房间条件。

## 数据库同学指出的问题

- `半小时`、`半个小时` 为30分钟，`一个半小时` 为90分钟；避免将 `B101半小时` 中的房号当成时长。
- 用途缺失则追问“自习还是讨论”。两边 MCP 都不得静默补成讨论。
- “现在可以走楼梯了”清除之前的 `lift_only`；其他无关补充不清除已明确的时间弹性约束。
- “安静优先”提示当前数据没有噪声字段，不能声称已经按安静程度验证。
- 第二组 MCP 补齐 `latest_end`、`required_building`、`origin`、`lift_only`、`flexible_time`；第一组也暴露时间弹性。
- 第二组原来的会话目标查找仅按 session 匹配，现在同时按 user 匹配；冲突恢复换用新操作令牌；取消预览显示全部分段。

## 有意保留的差异与边界

统一入口是同一个启动页，不是统一认证。两个界面使用各自的本机演示身份；第一组页面关闭后不会自动恢复身份。身份字段和确认令牌不能代替生产登录系统。

第一组主界面是表单，经 SDK 的 MCP 客户端执行。可选 `read_agent` 仍只读，未接入第二轮分支的完整多轮 Agent 控制器。第二组主界面是对话，默认规则解析，可选模型提取。长期偏好保存、对话追问和轨迹展示仍是第二组的额外能力；本次不把它们称为两边已经等价。

本次确认、取消与公共数据闭环可以做功能对照；尚不能把表单和对话直接当成同等任务的模型性能实验。正式跨框架评估还需要冻结一致的自然语言入口、模型、工具预算、数据快照及测试集。没有重跑真实模型实验，没有把旧270条/第二轮结果移植到新结构。

第一组确认 MCP 签名已升级：先 `prepare_booking(request, session_id, user_id)`，再 `confirm_booking(action_id, session_id, user_id, candidate_id)`；不再接受客户端自行指定预约分段。取消由 `prepare_cancel` 生成操作，确认仍走 `confirm_booking` 且不传候选。模型只读连接不暴露这些工具或私人预约列表。历史旧示例应参照当前 `contracts/README.md`。

## 验证入口

```powershell
Push-Location subgroup_one_OpenAI_SDK
uv run --locked python -m pytest -q
Pop-Location
Push-Location subgroup_two_LangChain
uv run --locked --extra dev python -m pytest -q
Pop-Location
python evaluation/verify_shared.py
python scripts/launch_project.py --smoke --no-browser
```

联合验证每次使用临时数据库，验证 SDK 订2席、LangChain订2席、双方各自取消后的余位序列 `7 → 5 → 3 → 5 → 7`，以及两边课表数据一致。单元/集成测试另覆盖未确认不写入、身份/会话不匹配、过期、旧操作、重复点击、后段失败回滚、整份方案取消和真实 MCP 往返。启动冒烟验证两个应用页和入口页的 HTTP 200，并结束子进程。

本地实际记录（2026-12-03）：

- 第一组目录 `uv run --locked python -X utf8 -m pytest -q`：74 passed，20.16秒。随后新增替代方案测试，运行 `uv run --locked python -X utf8 -m pytest -q tests/test_booking_flow.py::test_conflict_replacement_is_not_automatically_booked`：1 passed，1.25秒。合计覆盖75项；未把两次运行写成一次全量结果。
- 第二组目录 `uv run --locked --extra dev python -X utf8 -m pytest -q`：15 passed，5.00秒。
- 根目录 `.venv/Scripts/python.exe -X utf8 evaluation/verify_shared.py`：上述余位序列与公共课表一致检查通过。根目录虚拟环境是本机已有环境；新机器使用任意 Python 3.12 执行此调度脚本，子任务实际使用各子项目的环境。
- 根目录 `.venv/Scripts/python.exe -X utf8 scripts/launch_project.py --smoke --no-browser`：三个页面均HTTP 200，随后退出子进程。
- 两个子项目各自 `uv pip check` 通过；第二组 `uv lock --check` 通过。
- 根目录 `.venv/Scripts/python.exe -X utf8 -m compileall -q database scripts subgroup_one_OpenAI_SDK/app subgroup_one_OpenAI_SDK/domain subgroup_one_OpenAI_SDK/mcp_server subgroup_two_LangChain/app`、`node --check subgroup_two_LangChain/app/static/app.js` 和 `git diff --check` 通过。

中间检查曾因新要求“用途必须明确”导致4条旧测试失败：已将完整预约场景明确写为讨论，另外新增用途追问测试。新增时长测试曾暴露 `B101半小时` 被误解析为6090分钟，已加入房号边界并复测。分段取消测试最初使用了不可预约场地，已改成可预约 C406、在临时库隔离时间占用；没有修改真实种子数据以迎合测试。

CI 已添加第二组锁定依赖、测试和联合验证。本次功能对齐发布于 `codex/align-shared-workflows` 分支；远端 CI 状态以该分支对应提交的 GitHub Actions 为准。此次没有改教学工作簿和种子数据，也没有修改第二轮基线分支。启动与回调已验证；未声称做过完整人工浏览器验收或真实模型重评估。

发布记录：功能对齐代码提交 `9396771` 已推送；[该提交的 Windows 与 Ubuntu CI](https://github.com/GU143312/CampusVenueAssistant/actions/runs/47120598365)均通过，包括两组测试及跨项目联合验证。后续混合交互仍为待组员确认的文档提案，尚未实现。
