# 研讨室 Agent

一个受约束、可确认、能从并发冲突中恢复的校园研讨室预约 Web。项目使用公共两周课表中的模拟场地，不连接真实学校系统；数据库是唯一事实源，模型只负责理解、协调和解释。

## 已实现范围

### P0

- 工具使用：查询、规则检查、排序、创建、取消和验证均通过白名单工具；没有任意 SQL 工具。
- 人在回路：创建和取消都会先生成有时效的 `pending_action`，再次确认后才写入。
- 护栏：结构化参数、所有权校验、候选白名单、工具调用预算、输入注入拦截、恢复次数上限。
- 异常恢复：提交时被抢订会自动重查、重排并要求用户对新方案再次确认。
- 优先级排序：人数、设备、时间等硬约束先过滤；楼栋、容量利用率、距离和授权偏好再确定性打分。
- 幂等与事务：SQLite `BEGIN IMMEDIATE` 完成“冲突检查 + 写入”，`idempotency_key` 防止重复提交。

### P1

- 提示链：意图识别 → 结构化需求 → 并行读取 → 排序 → 一次复核 → 确认 → 执行 → 回读。
- 路由：搜索/预约、查看记录、取消、记忆偏好和帮助分别处理。
- 并行化：空闲场地、预约政策和用户偏好使用 LangChain `RunnableParallel` 并行读取；写操作绝不并行。
- 记忆：会话目标和消息持久化；只有用户明确说“记住”时才写长期楼栋偏好。
- 目标监控：`task_runs` 保存结构化目标、当前状态和恢复次数。
- 反思：候选排序后只执行一次有界事实复核，不允许无限自我循环。

## 技术结构

```text
浏览器 HTML/CSS/JS
        │
      FastAPI
        │
BookingCoordinator
├─ 确定性护栏和路由
├─ LangChain RunnableParallel
├─ 可选结构化模型链
├─ 白名单 BookingTools
└─ 一次有界反思
        │
 SQLite + 本地 FastMCP 服务
```

默认是完全离线的确定性模式，所有核心流程均可演示。配置 `OPENAI_API_KEY` 和 `AGENT_ENABLE_LLM=true` 后，需求提取与复核会启用 LangChain 结构化模型链；模型不可用时自动回退，不影响数据库安全边界。

项目没有直接编写 LangGraph。只有将来需要服务重启后的长时间中断恢复、复杂循环或跨进程检查点时，才值得增加自定义 LangGraph。

共享场地、初始预约和规则位于 [database](../database/README.md)。同机联合演示会读取两组共用的 SQLite 文件。

## 本地运行

PowerShell：

```powershell
uv sync --locked --extra dev
.\run.ps1
```

打开 <http://127.0.0.1:8000>。

如果要启用模型链，复制 `.env.example` 的值到当前终端环境，至少设置：

```powershell
$env:AGENT_ENABLE_LLM = "true"
$env:AGENT_MODEL = "openai:gpt-4.1-mini"
$env:OPENAI_API_KEY = "你的密钥"
```

应用不会读取或保存密钥到数据库。

## MCP 服务

同一组安全工具可以通过本地 MCP 服务调用：

```powershell
.\.venv\Scripts\python.exe -m app.mcp_server
```

MCP 写工具只接受服务器先前生成的待确认操作，不允许客户端构造任意数据库写入。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

测试覆盖：

- 多轮补全缺失信息；
- 人工确认前零写入；
- 重复确认幂等；
- 并发抢订后的恢复与再次确认；
- 提示注入/绕过确认拦截；
- 长期偏好影响排序；
- 取消预约的权限与确认门；
- 只读意图路由。

## 推荐现场演示

1. 点击“完整预约请求”，查看目标提取、并行查询、排序和复核轨迹。
2. 在候选上点击“模拟被抢订”。
3. 再点击“确认此方案”，展示提交冲突、自动重查和再次确认。
4. 确认新方案，切换到“预约”标签查看数据库回读结果。
5. 输入 `取消预约 BK-...`，展示取消同样需要确认。

## 主要目录

```text
app/
├─ agent/
│  ├─ coordinator.py   # 路由、目标状态、确认与恢复
│  ├─ parser.py        # 离线结构化需求提取
│  ├─ llm_chains.py    # 可选 LangChain 模型链
│  └─ tools.py         # 白名单工具与审计
├─ static/             # Web 界面
├─ db.py               # SQLite、事务、幂等和模拟数据
├─ main.py             # FastAPI
└─ mcp_server.py       # 本地 MCP 接口
tests/
└─ test_agent_flow.py
```



## 共同入口与功能对齐

根目录 `Run-Project.ps1` 同时启动两条路线，入口为 http://127.0.0.1:8080。单独运行方式仍保留。课表侧栏可查指定房间整日占用；取消预览展示所属方案的全部分段。

用途未明确时会追问，不再默认讨论；支持“半小时”和后续取消电梯限制。MCP 查询补齐最晚结束、必须楼栋、出发点、电梯和时间弹性参数。依赖版本冻结于 `uv.lock`，CI使用相同锁定安装。

[功能对齐表与边界](../docs/FUNCTION_ALIGNMENT.md)记录共同业务能力以及仍然不同的交互、长期记忆和模型入口。本次离线验证不代表真实模型成功率。
