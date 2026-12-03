# Agentic AI 期末项目 · 校园场地助手

两组使用相同的模拟房间、预约和政策，比较两种 Agent 框架怎样处理同一个场地请求。两组都可查余位、查看整日课表、确认预约、查看和取消自己的预约。第一组以结构化表单连接 MCP，第二组通过对话收集需求并确认。

| 小组与分工 | 实现与启动入口 |
| --- | --- |
| Subgroup one · OpenAI Agents SDK + MCP | 维护场地查询、确认、冲突重查、整份方案取消、课表与 Gradio 表单。[子项目说明](subgroup_one_OpenAI_SDK/README.md) |
| Subgroup two · LangChain + MCP | 维护需求提取、候选排序、确认、预约和冲突恢复，以及 FastAPI 界面。[子项目说明](subgroup_two_LangChain/README.md) |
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

功能对齐情况、保留差异与验收命令见 [FUNCTION_ALIGNMENT.md](docs/FUNCTION_ALIGNMENT.md)。统一入口保留表单/对话两种交互，不共享登录身份。

**联合演示**　在两个终端中分别从根目录运行一条命令。

| 终端 | 命令 | 界面 |
| --- | --- | --- |
| 第一组 | `.\subgroup_one_OpenAI_SDK\Run-Demo.ps1` | Gradio，通常为 http://127.0.0.1:7860 |
| 第二组 | `.\subgroup_two_LangChain\run.ps1` | FastAPI，http://127.0.0.1:8000 |

默认演示时钟是 **2026-12-07 07:45（UTC+08）**。两组在同一台电脑上默认打开 `database/local/campus-v2.sqlite`。第一组普通查询不限房间，用途须主动选择；点击共同示例可填入 B101 自习案例。确认 2 席后，在第二组输入“12月7日18:30–19:00，2人自习30分钟，只看B101”，候选显示余位 5。运行 `python evaluation/verify_shared.py` 可在临时库复现双向验证。其他电脑可以生成相同的初始数据，各机后续写入只保存在本地。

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
