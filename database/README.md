# 公共模拟数据集

数据集 `campus_shared_v1`，规则 `shared_rules_v1`。默认从 2026-10-20 起连续 7 天。两组都从本目录初始化，并读取同一份政策文件。

| 文件 | 维护内容 |
| --- | --- |
| [seed/rooms.json](seed/rooms.json) | 10 间房的唯一编号、容量、设备、资格、距离及安静程度 |
| [seed/daily_bookings.json](seed/daily_bookings.json) | 每天重复的 4 条模拟预约，7 天共 21 条有效、7 条已取消 |
| [policies.json](policies.json) | P001–P006 条款、检索关键词和规则版本 |
| [migrations/001_campus.sql](migrations/001_campus.sql) | 第一版公共 SQLite 表和索引 |
| [campus_dataset.py](campus_dataset.py) | 单事务建表、装载种子、检查已有库版本 |

## 字段版本与样本来源

字段版本为 `campus_schema_v1`。编排样本前请查看[字段字典](../contracts/data-fields-v1.md)。在根目录运行 `python database/campus_dataset.py --check` 可只读校验种子和数据库结构。

- `rooms.room_id` 是两组关联场地的键。沿用第一组 B、C 两栋的房间、容量、设备和占用基线，以保留已有 16 个可行时段的对照案例。B205 停用，C304 需要实验室资格，普通用户可查询其余 8 间。
- 设备编码 `projector`、`whiteboard`、`video_conference`，对应第二组界面的投影、白板、视频会议。楼栋编码 B、C 对应 B座、C座。
- `distance_to_library` 的单位为米。`noise_level` 为 1–5，越小越安静。B201、B204、C305 沿用第二组同号房间的距离和噪声值，其余 7 间使用本版补充的模拟值，仅用于排序演示。
- `bookings` 通过 `room_id` 引用房间。`start_at`、`end_at` 为 UTC+08 的本地 ISO 时间，`start_ts`、`end_ts` 由 SQLite 换算为 Unix 秒。有效状态为 `CONFIRMED`，取消为 `CANCELLED`。占用区间包含开始时刻、不包含结束时刻。
- `metadata` 记录版本、起始日和覆盖天数。公共政策规定 08:00–22:00 开放，单次 30–120 分钟，步长 30 分钟。P006 保留第二组已有的写入前确认要求。
- [第二份迁移](migrations/002_agent_state.sql)统一建立会话、待确认操作、偏好和审计表，由第二组应用写入。已有公共库首次升级时补齐缺失的表和版本记录，保留既有预约和会话。第一组通过只读连接查询公共业务数据。

## 初始化与版本

在工作区根目录执行。重复运行会复用有效实例，保留已确认的预约。

```powershell
python database/campus_dataset.py
```

对照实验可以指定新路径和起始日期，每组各建一份。例如使用以下命令创建两个独立的初始状态。

```powershell
python database/campus_dataset.py --db database/local/sdk-trial.sqlite --base-date 2026-10-20
python database/campus_dataset.py --db database/local/langchain-trial.sqlite --base-date 2026-10-20
```

从根目录在每组自己的终端中设置 `$env:CAMPUS_DB` 为对应文件的绝对路径。第二组若已配置 `AGENT_DB_PATH`，该变量优先。要使用其他日期，同时设定带 UTC 偏移的 `CAMPUS_NOW` 并建立覆盖该日期的新库。运行库和 SQLite 临时文件位于忽略目录 `local/`。旧子项目的库可保留作历史对照，联合演示使用本版初始化入口。

后续结构变化在 `migrations/` 追加有序脚本，同时更新初始化入口和版本检查。修改场地、种子或政策后更新相应版本并用新路径生成实例。
