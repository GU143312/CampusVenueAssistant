# 大组架构与演示材料

| 路线 | 请求经过的组件 | 数据访问 |
| --- | --- | --- |
| OpenAI Agents SDK | Gradio 表单 → SDK 的 MCP 客户端 → 本地 MCP 查询服务 | 公共查询；确认后事务预约/取消；模型连接保持只读 |
| LangChain | FastAPI 对话 → BookingCoordinator → LangChain 并行读取与排序 → 用户确认 | 查询同一份数据，通过事务写入预约；另提供 MCP 工具入口 |

## 联合演示

1. 按[根目录启动说明](../README.md)打开两个界面。
2. 在第一组输入 2026-12-11、15:30–19:30、6 人、120 分钟、需要投影，记录候选。
3. 在第二组输入“12月11日下午三点半以后，六个人讨论，用两小时，要投影，最好在C座。”选择第一组也有的候选并明确确认。
4. 刷新第一组查询，核对该房间的重叠时段已消失。需要复现初始候选数时，使用新的模拟实例。

已有的[第一组架构说明](../subgroup_one_OpenAI_SDK/docs/ARCHITECTURE.md)和[第二组技术说明](../subgroup_two_LangChain/README.md)保留在各自目录。后续大组报告和演示材料放在本目录。

最新共享功能、统一入口和验证边界见 [功能对齐表](FUNCTION_ALIGNMENT.md)。

下一阶段的[混合交互约定（讨论稿 v0.2）](HYBRID_INTERACTION_AGREEMENT.md)供组员确认后实施，另有可转发的 [Word 版本](agreements/校园预约助手_混合交互约定_讨论稿_v0.2.docx)。讨论稿中的验收场景不是已完成结果。
