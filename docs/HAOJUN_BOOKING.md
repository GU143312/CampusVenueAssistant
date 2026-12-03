# Sun HaoJun · Subgroup 1 工具与数据

## 现场演示（约 1 分钟）

从仓库根目录在 PowerShell 运行。若是新电脑，先按本分支 README 执行 `uv sync --locked`。

```powershell
.\.venv\Scripts\python.exe -m scripts.booking_demo
```

场景固定在 2026-10-20，申请 10 月 23 日 B201 的 15:30–17:30，6 人，需要投影。两次提示分别确认预约、取消，输入 y 同意，直接回车则放弃该操作。演示使用一次性数据库，退出后清理，不需要模型密钥。

| 台上动作 | 观众看到什么 | 数据库里发生什么 |
|---|---|---|
| 同意预约，程序模拟回执丢失后重发 | 两次回执相同，显示同一 booking ID | 该演示用户只有 1 条有效预约 |
| 程序模拟另一份确认抢同一时段 | CONFLICT，有效数仍为 1 | 保留先提交的预约，没有替用户选别的房间 |
| 同意取消，程序重发一次取消 | cancelled，两次回执相同 | 保留取消记录，有效数变为 0 |

台上脚本按顺序提交，便于看清输出。同时写入的情形由测试使用两个线程、两个 SQLite 连接和同步屏障覆盖。

## English speaking notes（约 2 分钟）

**Proposal slides 6–7 · Who can write?**

“Our search agent can list free rooms, read schedules and look up policies. A search result only tells us what was free at that moment. To book B201, the user approves a specific date, start time and end time. The controller then records that choice. The booking tool requires the session, confirmation token and request key. It cannot use that ID to change the room, extend the meeting or claim laboratory access.”

**Slide 10 · What if two submissions arrive together?**

“Imagine two people see B201 free at 3:30. SQLite lets one writer enter the booking transaction first. Inside that transaction we check the room, capacity, equipment and time overlap, then save the booking and its receipt together. The second writer checks the updated schedule and gets a conflict. A retry after a lost response works differently. The same approval already has a saved receipt, so the caller receives the same booking ID.”

**Slide 11 · What happens after a conflict or cancellation?**

“Here the active booking count stays at one after the competing request. The controller can search again and show alternatives. Choosing another slot requires fresh approval. Cancellation also requires confirmation, and the server checks who owns the booking. After cancellation the count drops to zero. Repeating the cancellation returns the saved receipt. This demonstration uses a local simulated database.”

## 接口与验证

可信控制器用 `prepare` 将候选绑定到当前会话和需求版本。每次新对话会使旧提案失效，提案在 10 分钟后过期。点击确认后，控制器调用 `approve`，再通过预约 MCP 服务执行 `create_booking` 或 `cancel_booking`，提交同一个会话 ID、确认令牌和请求键。已执行请求的重试会返回原回执。会话只能取消在本会话名下的预约。

演示只展示冲突回执。如需验证冲突后自动重查、展示替代方案和重新确认，在仓库根目录运行 `uv run --locked python -m scripts.check_booking`。并发提交的回归测试见 `tests/test_booking.py`。
