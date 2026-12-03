# 混合交互实现与验收

更新：2026-12-04。分支：`codex/align-shared-workflows`。本次由项目负责人“都确认，现在开始构建”授权；实现基于已上传的 v0.2 交互约定。项目负责人已于12月4日要求提交、推送并录制演示。本文描述本轮实际实现，不能替代旧研究分支的实验报告。

## 当前页面

运行根目录 `Run-Project.ps1`，打开 `http://127.0.0.1:8080`。一个 React 页面通过右侧技术路线切换连接 SDK 7860 或 LangChain 8000；共享课表与预约余位，各自保存用户和会话。浏览器保存随机演示身份，服务器持久化需求版本、历史和确认操作。刷新恢复状态，不自动执行预约。

左侧为预约助手、我的预约；中间为聊天、追问、候选和独立信息查询；右侧为需求清单。窄屏用右上角按钮展开清单。清单修改和自然语言修改走同一份状态。候选明确展示人数、用途、房间、时段、净使用分钟、插座原始记录；分段显示每一间及转场，确认时再次复核。

页面采用 React、Base UI Dialog/Tabs、Lucide 图标和 Vite 构建。参考了 [Cal.com 的 coss ui](https://coss.com/ui)、[Base UI](https://base-ui.com/react/overview/quick-start) 和 [Lucide](https://lucide.dev/guide/react) 的组件与信息组织方式；未复制整套网站或宣称使用未安装的设计工具。源码在 `frontend/src`，锁定依赖在 `frontend/package-lock.json`，浏览器资产在 `web/app`。正常启动无需 Node；前端修改后运行 `npm run lint` 和 `npm run build`。

## 机制与代码对应

| 机制 | 实现与验证入口 |
| --- | --- |
| 共用字段、五种需求状态、局部编辑 | `database/hybrid_contract.py`、`hybrid_parser.py`；`test_hybrid.py` 的 ambiguity、local_changes、missing_purpose 场景 |
| 不猜“9点”；保留已明确字段；最多两项追问 | 保守规则提取 + 两个模型适配器；模型提议未获确定性支持时需清单核对 |
| 需求版本、幂等消息、持久化确认、归属与20分钟TTL | `database/hybrid_service.py`；stale、replay、restore、expiry、racing_confirm 测试 |
| 失败后废止旧确认 | 解析失败和非法编辑记录未解决问题；查询超时返回错误并保留废止结果；模型网络调用之前先锁定新版本并废止旧确认，迟到响应不能覆盖新编辑；failed_change、query_timeout、pending_model 测试 |
| 独立插座、通勤、课表问答 | 单独 `info` 状态；按意图补必要信息；明确“应用到预约”才更改预约字段 |
| 插座类型、最低数量、硬条件/偏好 | `hybrid_rules.socket_evidence`；精确值、约数、未知、混合类型分开；每段检查并在提交时重读 |
| 插座偏好排序 | 先按条件可核验情况，再按“很多/每座附近、精确值、约数、未知”的明确启发式排序；精确值内部比较数量。该顺序不是实测数量比较，不把约数当下限 |
| 出发时间、路线、电梯、高峰、通勤上限与准时抵达 | `hybrid_rules.travel_details/qualify`；实际出发时刻参与计算。修正教学翼→图书馆方向的跨区转场估算 |
| 净时长与窗口、最多两间 | `database/availability.py`；分段扣除实际预留间隔，分别显示通勤、整理2分钟与缓冲；105分钟不能满足净120分钟 |
| 明确确认、抢订重查、整份取消 | 与 `booking_rules.reserve/cancel_plan` 在同一SQLite写事务中复核；新替代方案必须重新确认；两段一并预约和取消 |
| SDK 路线 | `subgroup_one_OpenAI_SDK/app/hybrid_api.py` 调用 Agents SDK；可信UI用SDK MCP客户端调用 `hybrid_workflow`，默认模型只读连接不暴露该工具 |
| LangChain 路线 | `subgroup_two_LangChain/app/hybrid.py` 的 Runnable 提取/分发流水线调用共享领域服务；保留原MCP与legacy API，未声称新流水线内部经过MCP |
| 一套前端协议 | `database/hybrid_api.py` 的 state/message/edit/confirm；本机8080来源CORS；React路由切换，独立身份与版本 |

数据库新增 `hybrid_sessions`、`hybrid_actions` 两张表；教学工作簿、16间房和486条初始占用没有改动。测试对时段或插座的更改仅在临时库进行。旧 Gradio 可在第一组目录运行 `python -m app.ui`；旧 LangChain 页面在 `/legacy`。

## 验证记录

以下命令从注明目录运行。模型冒烟以现有本机加密配置读取 DeepSeek `deepseek-flash`；未输出或迁移明文密钥。

| 命令/检查 | 实际结果 |
| --- | --- |
| 第一组 `.venv/Scripts/python.exe -X utf8 -m pytest -q` | 105 passed（21.13秒）；之后新增模型等待期间跨标签失效保护，并单独复测下行31项 |
| 第一组 `.venv/Scripts/python.exe -X utf8 -m pytest -q tests/test_hybrid.py` | 31 passed；含受控两间房105/120净时长、整份预约取消、二段插座、时钟/高峰、并发确认、超时与归属等 |
| 第二组 `.venv/Scripts/python.exe -X utf8 -m pytest -q` | 15 passed（最终一轮3.99秒） |
| 两个子项目 `uv pip check` | 通过 |
| 根目录 `python evaluation/verify_shared.py` | 真实SDK MCP与LC HTTP互通，余位7→5→3→5→7，公共课表一致 |
| 根目录 `python evaluation/verify_hybrid.py` | 相同脚本分别走SDK/MCP与LangChain HTTP；歧义、编辑同步、失败废止、独立查询、确认、重放、取消、恢复通过 |
| 根目录 `python evaluation/verify_hybrid_model.py --live` | 两条路线各两轮真实模型调用通过；首次保留时间歧义，补充后查询，未创建预约 |
| 前端 `npm run lint`、`npm run build` | 通过；JSX未定义组件检查已启用；本地编译并保留第三方许可证 |
| Python `compileall`、`git diff --check` | 通过；Git仅提示现有行尾规范转换 |
| 浏览器 | 最终 React 统一入口已实际走通歧义追问、快捷回复、候选、B101明确预约、我的预约、整份取消；清单人数改为3后候选同步；SDK/LangChain切换、C406插座独立查询、刷新恢复通过。已检查桌面及窄屏显示 |
| 根目录第一组 Python 执行 `scripts/launch_project.py --smoke --no-browser` | 两条路线及统一入口均返回 HTTP 200；随后使用隔离的 `work/hybrid-ui.sqlite` 重新启动最终预览 |

中间故障与修正：新版首次在有可选条件时因未导入 `Pencil` 图标而白屏。已补导入，用户可见页面刷新后已恢复并生成B101候选；新增 JSX 静态检查及 React 错误边界，异常不再只显示空白页。真实模型第一次曾把未提及的可选字段列为缺项，已将提取契约改成带原文证据的逐字段歧义，丢弃无原文支持的追问；之后完成两条路线真实两轮复测。ESLint 10 与当前 React lint 插件的peer版本不兼容，因此锁定兼容的 ESLint 9.39.5；未使用强制安装或忽略peer冲突。

## 边界与下一步

12月4日提交前整合：保留远端 `39c497e` 的旧 Gradio 多轮预约与 revision 检查；解决 `mcp_server/server.py` 相邻工具声明冲突，同时保留新版 `hybrid_workflow` 与旧版 `prepare_booking(..., revision)`。合并后的第一组完整 `pytest -q` 为112 passed（26.72秒），第二组为15 passed（3.72秒）；`evaluation/verify_shared.py`、`evaluation/verify_hybrid.py` 均通过。前端 `npm run lint`、`npm run build` 通过；许可证生成器清除末尾多余空行。

- 默认规则解析、可选真实模型；页面显示实际模式。真实API冒烟不代表自然语言覆盖率、稳定性、延迟/成本或框架优劣的正式对照结论。
- 设施记录不是实时空闲插座；Mixed未注明各类型数量，约数未知不保证最低数；通勤为模拟估算，未接校园导航或实时电梯。
- 用户随机标识用于本机演示，不能替代生产身份认证；没有新增统一登录、语音或复杂长期记忆。
- 静态日期示例与模拟课表是2026-12-07—20。任意自然语言仍可能无法解析；页面保留原值并追问，允许用清单修正。
- CI 已加入混合交互回归和前端静态检查/构建；远端结果应以本次提交对应的 Actions 运行记录为准，本地通过不代表远端已通过。
- 下一阶段应冻结同一模型、提示词、预算和数据快照，跑第三轮对照，记录追问、错误补全、插座漏约束、通勤超限、净时长误判与成本；旧270条/第二轮结果不能直接移植。
