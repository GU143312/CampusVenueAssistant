# 第二轮共同研究基线

Gu LanTian (1230003640) · Sun HaoJun (1230017538) · Liu Chang (1230003652)

共同分支：`codex/round2-baseline`。本次基线包含第二轮代码、失败诊断、模型配置、100 项自动化测试、故障与机制对照、两轮实验记录、冻结源码快照，以及 [组员任务书](TEAM_NEXT_TASKS.md)。第一阶段两个本地提交 `53b2b85`、`a4a0caf` 也包含在该分支历史中。

## 为什么与 main 分开

发布前获取远端发现 `main` 新增 `2617f20`，已移到 `subgroup_one_OpenAI_SDK/` 与 `subgroup_two_LangChain/`，并采用共享库 `campus_schema_v1`。其预约使用 `start_at/end_at` 和大写状态；本研究分支使用评估时的 Unix 秒字段与独立会话/回执表。

本分支不覆盖那笔整合提交，也不声称已经适配共享数据契约。两种代码应在不同目录工作，各自使用配套初始化脚本和数据库。未来合入主线需要单独做契约适配及联合验证，不能仅解决文本冲突就复用既有实验结论。

## 两位同学如何取得同一版本

建议先使用新目录，避免切换自己已有、尚未提交的工作：

```powershell
git clone --branch codex/round2-baseline https://github.com/GU143312/CampusVenueAssistant.git CampusVenueAssistant-R2
Set-Location CampusVenueAssistant-R2
git rev-parse HEAD
uv sync --locked --dev
.\.venv\Scripts\python.exe -m pytest -q
```

两位同学把 `git rev-parse HEAD` 得到的完整提交号相互核对。基线提交也可以用以下命令定位：

```powershell
git log -1 --format=%H -- docs/TEAM_BASELINE.md
```

该文件只在发布共同基线时更新；如有后续新版基线，记录新的明确提交号。开始实现后不要自行改变共同实验输入、模型配置或评分口径。

确认基线一致后，分别建立自己的工作分支：

```powershell
# 技术同学
git switch -c codex/alternative-search
# 研究/验收同学在其自己的克隆中执行：
# git switch -c codex/research-evidence
```

## 启动与验收

离线单元测试和故障检查无需 API Key：

```powershell
.\.venv\Scripts\python.exe -m scripts.check_booking --report work/booking-check.json
.\.venv\Scripts\python.exe -m scripts.check_resilience --report work/resilience-check.json
```

故障报告路径必须是新文件。真实聊天需要每个人自己的 DeepSeek 配置，在 Windows 使用本机加密配置：

```powershell
.\.venv\Scripts\python.exe -m scripts.configure_api set --provider deepseek
.\Run-Booking.ps1
```

启动后访问 `http://127.0.0.1:7862`，固定模拟日期为 2026-12-03，默认 `state` 版本。不要复制 API Key、DPAPI 文件或其他人的运行数据库。两轮评估报告是已保存证据；重跑真实模型会消耗 API 额度，应使用新的输出目录。

## 发布检查与边界

- 发布前完整本地测试：100 passed in 42.86s；原始研究记录保留各轮当时的测试时间。
- 发布会检查暂存内容、凭证、源码快照、实验指纹与报告完整性；不提交本机数据库、环境、运行日志或 presentation 素材。
- GitHub CI 对共同基线分支运行离线测试/验收，不调用模型；运行状态应在 GitHub Actions 核对，不能把本地通过写成远端通过。
- 目前仅证明该研究分支的实现和已测行为。共享库兼容、真实跨机器 UI、学校接口和生产多用户认证不在这次发布结论中。
