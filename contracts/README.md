# MCP 工具与公共字段

数据编排使用[公共数据与预约规则 v2](../database/README.md)。

两组以 `room_id`、UTC+08 的起止时刻和公共条款编号对照工具结果。当前 MCP 接口如下。

| 能力 | Subgroup one · OpenAI Agents SDK | Subgroup two · LangChain |
| --- | --- | --- |
| 查询 | `search_available_rooms(request)` 传入日期、时间窗、时长、人数和设备编码，返回候选、总数和裁剪标记 | `search_available_rooms(...)` 接受用户、日期、开始时间、时长、人数和中文设备等参数，返回排序后的候选列表 |
| 政策 | `search_policies(query, top_k)` 按关键词返回条款和来源 | `check_booking_policy(...)` 返回违规原因和公共条款 |
| 课表 | `get_room_schedule(room_id, date_local)` | 同名 MCP 工具及 `/api/room-schedule`；共用读取逻辑 |
| 我的预约 | 表单专用 `list_user_bookings(user_id)` | `list_user_bookings(user_id)` |
| 取消 | `prepare_cancel(booking_id, session_id, user_id)` 预览完整方案，再确认 | 对话生成取消操作并展示完整方案，再确认 |
| 确认 | 先 `prepare_booking(request, session_id, user_id)`，再 `confirm_booking(action_id, session_id, user_id, candidate_id)`；模型客户端只读 | `confirm_pending_action(...)` 校验会话、用户与已生成的待确认操作 |

第一组响应包含 `ok`、`code`、`data` 和错误信息，常见错误码包括 `INVALID_ARGUMENT`、`FORBIDDEN` 和 `DATA_OUT_OF_RANGE`。第二组使用工具返回对象、参数验证错误与业务异常，确认流程另有运行状态。调用方应按对应工具解析结果。

候选对照时将 B 与 B座、`projector` 与投影、带偏移与本地 UTC+08 时间分别归一化。对照使用相同的明确结束时间和排序前候选集合。两个界面的默认时间窗、排序及展示条数各自保留。

完整签名见[第一组服务](../subgroup_one_OpenAI_SDK/mcp_server/server.py)和[第二组服务](../subgroup_two_LangChain/app/mcp_server.py)。


用途必须明确（study/discussion）；第二组未说明时追问。第二组查询现支持 `latest_end`、`required_building`、`origin`、`lift_only`、`flexible_time`，与第一组对应参数对齐。比较时明确传入相同字段，不依赖默认值。

第一组取消确认复用 `confirm_booking`，只传取消操作的 action_id、session_id、user_id，不传 candidate_id。写工具只能消费服务端候选，不能由客户端提交任意 legs。所有分段按 plan_id 一次取消；取消预览必须展示全部分段。真实时间控制确认过期，固定演示时间控制课表范围。
