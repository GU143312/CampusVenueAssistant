# 两组公共数据字段 v1

本版固定校园场地实验的录入、存储和候选对照字段，结构版本为 `campus_schema_v1`。目前的 10 间场地和 28 条预约用于回归测试。正式实验可以替换或增加记录，沿用本页的列名、类型和编码。

## 场地 · 每间房一行

编辑 [rooms.json](../database/seed/rooms.json)。下列九项全部必填，两个项目从数据库读取同一组键。

| 字段 | JSON 类型及取值 | 含义 |
| --- | --- | --- |
| `room_id` | 唯一、非空字符串 | 场地主键。预约用此值关联场地 |
| `room_name` | 非空字符串 | 界面显示名称，可以使用中文 |
| `building` | 字符串，`B` 或 `C` | 楼栋编码。界面可显示 B座、C座 |
| `capacity` | 正整数 | 最大容纳人数，单位为人 |
| `equipment` | 不重复的字符串数组，可为空 | 设备编码为 `projector`、`whiteboard`、`video_conference` |
| `enabled` | 布尔值 | `false` 表示停用 |
| `requires_lab` | 布尔值 | `true` 表示需要实验室资格，普通演示用户不可用 |
| `distance_to_library` | 非负整数 | 距图书馆的模拟距离，单位为米 |
| `noise_level` | 整数 1–5 | 1 最安静，5 最嘈杂 |

SQLite 将布尔值存为 0/1，设备数组存为 JSON 文本。公共读取函数统一还原布尔值和数组。两组都读取距离和噪声，LangChain 路线可以用它们排序。

## 初始预约 · 每个房间时段一行

编辑 [daily_bookings.json](../database/seed/daily_bookings.json)。当前种子采用每日模板，以下四项全部必填。每条记录会在覆盖期内逐日展开。

| 字段 | 类型及取值 | 含义 |
| --- | --- | --- |
| `room_id` | 字符串，必须出现在场地表 | 被占用的场地 |
| `start` | `HH:MM`，24 小时制 | 当地开始时间 |
| `end` | 同日 `HH:MM`，晚于开始 | 当地结束时间；相邻预约可以接续 |
| `status` | `CONFIRMED` 或 `CANCELLED` | 只有有效预约参与占用判断 |

数据库中的预约以 `booking_id` 为主键，另外保存 `user_id`、`room_id`、`start_at`、`end_at`、`status`、`idempotency_key`、`created_at`。种子工具自动生成标识和审计字段。两组查询占用时均读取 `room_id`、`start_at`、`end_at`；时间格式为 UTC+08 本地 `YYYY-MM-DDTHH:MM:SS`。SQLite 自动生成 Unix 秒列 `start_ts`、`end_ts`。

每日模板适合让两组在可重复的条件下对照。按日期设置不同占用率需要另行扩展种子输入格式。

## 政策和版本

[policies.json](../database/policies.json) 的顶层字段为 `version`、`simulated`、`rules`、`clauses`。每条规则文本使用 `clause_id`、`title`、`text`、`keywords`、`source`。其中 `clause_id` 唯一，`keywords` 为字符串数组，其余为文本。两组引用同一条款编号。

| 规则字段 | v1 值 | 单位 |
| --- | --- | --- |
| `open_hour`、`close_hour` | 8、22 | UTC+08 本地小时 |
| `step_minutes` | 30 | 分钟 |
| `min_duration`、`max_duration` | 30、120 | 分钟 |
| `horizon_days` | 7 | 天，含基准日 |

`metadata` 的键包括 `schema_version`（字段版本）、`dataset`（样本版本）、`rule_version`（规则版本）、`base_date` 和 `horizon_days`。变更字段时追加迁移并提升字段版本；仅修改样本时更新样本版本。

## 两组怎样使用同一条数据

排序前，每个可行候选均包含上述 **9 个场地字段**和 **2 个时段字段** `start_at`、`end_at`。联合测试按房间和开始时刻配对，对全部 11 项逐项比较。第一组工具另外返回候选 ID 和条款引用；第二组界面另外展示分数和理由。

共同查询条件在[联合验证](../evaluation/verify_shared.py)中只写一次。两组现有调用入口的对应关系如下。

| 查询概念 | OpenAI Agents SDK | LangChain |
| --- | --- | --- |
| 查询日期 | `date_local` | `booking_date` |
| 时间窗和时长 | `earliest_start`、`latest_end`、`duration_minutes` | 内部目标使用相同字段；其 MCP 查询入口仅显式接收开始时间和时长 |
| 人数 | `participants` | `attendees` |
| 必需设备 | `required_equipment`，设备编码 | `required_features`，接收中文名称后映射到同一设备编码 |
| 楼栋偏好 | `preferred_building`，如 `C` | `preferred_buildings`，如 `["C座"]` |
| 楼栋硬约束 | `required_building` | 当前查询入口仅提供楼栋偏好，组间同条件评估使用共同支持的条件 |

## 全库表结构与检查

[基础表迁移](../database/migrations/001_campus.sql)定义 `rooms`、`bookings`、`metadata`。[应用状态迁移](../database/migrations/002_agent_state.sql)定义 `user_preferences`、`task_runs`、`pending_actions`、`tool_events`、`messages` 的全部列、键和索引。状态表由 LangChain 应用按交互过程写入，实验数据编排只需准备场地、初始预约和政策。

从工作区根目录执行以下命令，校验种子字段、类型、编码和房间引用，同时核对现有数据库的八张表及其索引。该命令以只读方式打开数据库。

```powershell
python database/campus_dataset.py --check
```
