# 校园场地查询助手

[![CI](https://github.com/GU143312/CampusVenueAssistant/actions/workflows/ci.yml/badge.svg)](https://github.com/GU143312/CampusVenueAssistant/actions/workflows/ci.yml)

BSAI408 课程项目，OpenAI Agents SDK + MCP 小组的共享预约演示。全部场地、预约和政策均为模拟数据，不连接学校系统。

Gradio 通过 Agents SDK 的 MCP 客户端查询两周课表。选择方案并点击确认后写入共享 SQLite。可选的语言模型查询入口只提供读工具。

## 多轮预约

打开 Gradio，在“预约对话”下逐条发送：

1. “周五，6人，需要投影”
2. “15:30–19:30，两小时，小组讨论，最好在C座”
3. “改成10人”

日期按页面显示的模拟时钟解释。每轮只更新提及的条件，并将结果显示在同一份可编辑表单。人数变化后旧候选及其待确认操作失效。离线模式支持这些明确格式；未识别的要求会阻止查询，用户可补充、明确撤销，或核对表单后提交。模型模式需主动选择并配置凭据，会向配置的模型发送最近几轮对话和当前需求。模型只返回字段变更，无法确认预约。确认与取消仍由独立按钮执行。

若没有完整匹配，表格和选项显示所需时长、净使用分钟、差额和换房次数；此时不默认选中候选。抢订后系统按原条件重查，需重新选择并确认。同一会话的每次需求编辑都会增加数据库版本，慢查询完成时只能发布对应当前版本的结果。

## 本机启动

在此目录打开 PowerShell：

```powershell
.\Run-Demo.ps1
```

如果本机执行策略禁止脚本，可运行同等命令，无需修改系统执行策略：

```powershell
$env:PYTHONUTF8 = '1'
$env:CAMPUS_NOW = '2026-12-07T07:45:00+08:00'
.\.venv\Scripts\python.exe -m app.ui
```

打开终端打印的本地地址（通常为 http://127.0.0.1:7860）。Ctrl+C 停止。服务仅监听本机，share=False。

固定演示时间是 2026-12-07 07:45 UTC+08，不是电脑当前时间。普通查询默认不限房间，用途必选；B101 自习改为可点击示例。固定时钟可避免汇报当天演示数据失效。

## 新机器安装

从完整的大组工作区打开本目录，保留相邻的 `../database/`。安装 Python 3.12 和 uv 后运行以下命令。

```powershell
uv sync --locked
.\Run-Demo.ps1
```

启动脚本会初始化或复用公共模拟库。需要独立的对照实验库时，请使用[公共数据库说明](../database/README.md)中的初始化命令。

## 验证

```powershell
.\.venv\Scripts\python.exe -m pytest -q
$env:CAMPUS_NOW = '2026-12-07T07:45:00+08:00'
.\.venv\Scripts\python.exe -m scripts.smoke
```

smoke 固定使用 2026-12-11 的演示场景。测试使用临时库，检查硬约束、排序、相邻和重叠时段、取消记录、资格、隐私、错误分类和真实 MCP 往返。结果见 docs/VERIFICATION.md。

## 演示步骤

1. 点击共同 B101 示例，查询 12月7日 18:30–19:00 的 B101 自习座位。初始余位为 7。
2. 选择方案并确认 2 席。第二组在同一库查询该时段时应显示 5 席。
3. 换成小组讨论，同一间房在这段时间不能独占。其他场景见[英文课表](<../database/seed/Campus Timetable.xlsx>)。

4. 展开“我的预约与取消”，查看完整方案，预览后确认取消；取消所有分段后余位恢复。
5. 展开“单间教室整日课表”，输入日期和房号，查看教学、清洁和预约占用。

待确认操作保存于服务端，20分钟过期。输入条件改变会废止旧操作；并发冲突后自动重查，替代方案仍需再次确认。完整说明见 [功能对齐表](../docs/FUNCTION_ALIGNMENT.md)。

## 后续真实模型联调

agent_layer/read_agent.py 是可选单Agent入口。Windows可用DPAPI加密保存API Key与模型ID，入口启动时自动读取；其他系统使用OPENAI_API_KEY与AGENT_MODEL环境变量。环境变量优先于保存值；.env.example不会自动加载，密钥不要加入仓库或截图。当前未进行真实模型调用，不能据此宣称自然语言成功率。

首次保存（在你自己的交互式终端输入；密钥不显示）：

```powershell
.\.venv\Scripts\python.exe -m scripts.configure_api set
.\.venv\Scripts\python.exe -m scripts.configure_api status
```

如果当前终端已经设置好OPENAI_API_KEY和AGENT_MODEL，也可以直接加密保存，无需重输：

```powershell
.\.venv\Scripts\python.exe -m scripts.configure_api set --from-env
```

此操作不联网、不调用模型。文件位于`%LOCALAPPDATA%\CampusVenueAssistant\credentials.dpapi`，在Git仓库之外，并限制为当前用户访问。重启后，同一Windows用户运行下方模型入口会自动解密读取。不要复制该文件给组员；每人保存自己的配置。完整说明见[DPAPI配置指南](docs/DPAPI_SETUP.md)。

```powershell
.\.venv\Scripts\python.exe -m agent_layer.read_agent "2026-12-11，6人讨论，15:30至19:30之间使用120分钟，必须有投影，偏好C座。请查可用场地和规则。"
```

该入口设置90秒整轮超时、8轮上限，默认关闭云端Trace；将模型说明与工具回执分别输出。它目前没有跨轮对话记忆或输出事实复核控制器，不用于自动确认业务事实。模型ID待账户验证，不硬编码或臆测。

Gradio 默认使用离线中文演示。只有主动选择真实模型模式时，聊天解析才读取模型配置并使用 API 额度。

## 项目结构

| 路径 | 用途 |
|---|---|
| app/ | Gradio表单、SDK MCP连接与信封解析 |
| agent_layer/ | 可选真实模型单Agent入口 |
| mcp_server/ | 三个只读工具及确认表单专用写入工具，stdio 传输 |
| domain/ | 请求校验、排序、时段冲突和政策关键词检索 |
| storage/ | SQLite只读连接 |
| ../database/policies.json | 模拟政策文本和版本 |
| scripts/ | 可复现种子与MCP冒烟检查 |
| tests/ | 自动化业务和MCP测试 |
| docs/ | 范围、契约、proposal计划和验证记录 |

数据库、虚拟环境、密钥、运行日志不入版本控制。GitHub仓库为 [GU143312/CampusVenueAssistant](https://github.com/GU143312/CampusVenueAssistant)，默认分支main。

## GitHub配置与协作

每次推送main、向main提交PR或手动触发CI，GitHub Actions都会在Windows与Ubuntu安装锁定依赖，运行测试、生成模拟库、执行真实MCP往返检查和编译检查。CI不调用语言模型，不需要任何GitHub Secrets；运行令牌仅有代码读取权限。

GitHub托管代码和自动测试，不会部署本机Gradio服务。组员获得私有仓库权限后，按上方步骤在各自电脑运行。成员名单尚未提供，因此未自动邀请协作者。

当前没有配置自动合并。uv.lock是依赖更新的主依据；修改依赖后重新导出requirements.lock.txt：

```powershell
uv export --frozen --no-hashes --format requirements-txt --output-file requirements.lock.txt
```

Linux启动命令：

```bash
uv sync --locked
uv run --locked python -m scripts.seed --base-date 2026-12-07
CAMPUS_NOW=2026-12-07T07:45:00+08:00 GRADIO_ANALYTICS_ENABLED=False uv run --locked python -m app.ui
```
