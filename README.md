# Agentic AI 期末项目 · 校园场地助手

两组使用相同的模拟房间、预约和政策，比较两种 Agent 框架怎样处理同一个场地请求。当前主入口统一为**对话＋需求清单**：聊天收集需求，清单显示缺项、歧义和可修改条件，预约与取消独立确认。同一网页可切换 OpenAI Agents SDK 与 LangChain，两边共享余位，各自保存对话。

| 小组与分工 | 实现与启动入口 |
| --- | --- |
| Subgroup one · OpenAI Agents SDK + MCP | Agents 提取建议；SDK MCP 客户端执行共享版本化会话和确认工具。旧 Gradio 表单保留为辅助入口。[子项目说明](subgroup_one_OpenAI_SDK/README.md) |
| Subgroup two · LangChain | LangChain Runnable 流水线提取建议、调用相同规则与事务服务；旧对话 API 和 MCP 保留。[子项目说明](subgroup_two_LangChain/README.md) |
| 两组共同维护 | 场地字典、种子预约、政策版本和跨框架对照场景。个人分工待组员补充。 |

共同调整课表请打开[英文课表](<database/seed/Campus Timetable.xlsx>)。固定教学周为 2026-12-07 至 2026-12-20。编排方式、导入命令和字段见[公共数据库说明](database/README.md)。

## 从根目录启动

以下命令使用 PowerShell 和 Python 3.12。两组各自安装依赖，默认离线演示无需模型密钥。保留两个子项目与 `database/` 的相对位置。

**第一次准备环境**

```powershell
python database/campus_dataset.py
Push-Location subgroup_one_OpenAI_SDK
uv sync --locked
Pop-Location
Push-Location subgroup_two_LangChain
uv sync --locked --extra dev
Pop-Location
```

**统一入口**　准备好两个环境后，在根目录运行 `.\Run-Project.ps1`。打开 http://127.0.0.1:8080 选择两条路线；Ctrl+C 停止两个服务。也可以运行 `python scripts/launch_project.py`。端口已占用时会提示退出，不会关闭其他进程。

当前实现与验收入口见 [HYBRID_IMPLEMENTATION.md](docs/HYBRID_IMPLEMENTATION.md)。前端为 React + Base UI + Lucide；编译产物随仓库提供，日常演示不需要 Node。技术路线切换不等于统一登录。之前的表单/对话对齐记录见 [FUNCTION_ALIGNMENT.md](docs/FUNCTION_ALIGNMENT.md)。

**联合演示**　在两个终端中分别从根目录运行一条命令。

| 终端 | 命令 | 界面 |
| --- | --- | --- |
| 第一组 | `.\subgroup_one_OpenAI_SDK\Run-Demo.ps1` | 混合交互，http://127.0.0.1:7860 |
| 第二组 | `.\subgroup_two_LangChain\run.ps1` | FastAPI，http://127.0.0.1:8000 |

默认演示时钟是 **2026-12-07 07:45（UTC+08）**。两组在同一台电脑上默认打开 `database/local/campus-v2.sqlite`。普通查询不限房间，用途须主动说明；输入 B101 自习示例时才指定房间。确认 2 席后，在第二组输入“12月7日18:30–19:00，2人自习30分钟，只看B101”，候选显示余位 5。运行 `python evaluation/verify_shared.py` 可在临时库复现双向验证。其他电脑可以生成相同的初始数据，各机后续写入只保存在本地。

## 混合交互如何使用

输入“明天9点，6个人，要投影”，系统先问上午／晚上以及其他关键缺项；回答“晚上，讨论，一小时”后，清单保留已有条件。点击清单可局部编辑；任何需求修改，包括未能解析的修改，都会废止旧确认。

可独立询问“C406是什么插座，有几个？”、“从B101到O805只坐电梯要多久？”、“查看12月7日C508课表”。这些问答不强迫填写预约人数，也不会改掉原来的预约条件。插座约数不能保证最低数量；通勤采用实际出发时刻；分段方案区分净使用时长与转场时间，并逐间核验。

### 可选的规则检索与跨对话偏好

两条路线的现有聊天框均支持两个默认关闭的离线实验。`CAMPUS_RULE_RETRIEVAL` 可选 `keyword` 或 `tfidf`，输入「/规则 实验室需要什么资格」可查看原文和出处。`CAMPUS_PREFERENCE_MEMORY=1` 开启后，输入「/同意记住 楼栋 N」可授权下次排序使用该偏好，「/查看偏好」和「/清除偏好」可管理本路线当前用户的记录。普通预约对话不会自动保存偏好。[运行方法与独立对照结果](evaluation/EXPERIMENTS.md)

### 可选的真实模型模式

默认规则解析可离线验收。启用模型时，在启动终端设置：

```powershell
$env:CAMPUS_HYBRID_LLM = '1'
.\Run-Project.ps1
```

两条路线读取同一份现有 Windows 当前用户 DPAPI 配置，支持之前保存的 DeepSeek provider，不复制密钥。也可用 `DEEPSEEK_API_KEY`（或 `OPENAI_API_KEY`）、`CAMPUS_MODEL`、`CAMPUS_MODEL_BASE_URL` 设置环境配置。新机器可在第一组目录运行 `uv run python -m scripts.configure_api set --provider deepseek`，在自己的终端隐藏输入密钥。不要把密钥写进前端或提交到仓库。

模型只提出变更；规则验证不了的建议会要求用户核对。模型失败时旧确认失效，不会沿用旧方案下单。两条路线的模型冒烟命令为 `python evaluation/verify_hybrid_model.py --live`（有API调用）；这不是正式框架对照实验。

### 修改前端

```powershell
cd frontend
npm ci
npm run lint
npm run build
```

源码在 `frontend/src/`，构建输出到 `web/app/` 并更新公共入口 `web/index.html`。需要 Node 24；正常运行现有构建不需要 Node。静态检查包含 JSX 未定义组件，页面异常时有恢复提示。页面在 `http://127.0.0.1:8080` 查看；修改并构建后刷新即可。

## 公共目录

| 目录 | 内容 |
| --- | --- |
| [database](database/README.md) | 共享表结构、场地、初始预约、政策和初始化命令 |
| [contracts](contracts/README.md) | 两组 MCP 工具输入、返回结构、错误处理与字段对照 |
| [evaluation](evaluation/README.md) | 使用相同初始状态的对照场景和可运行的联合验证 |
| [docs](docs/README.md) | 大组架构、演示步骤与报告材料入口 |

首次获取完整项目时，克隆仓库后从根目录运行以上命令。

```powershell
git clone https://github.com/GU143312/CampusVenueAssistant.git
cd CampusVenueAssistant
```
