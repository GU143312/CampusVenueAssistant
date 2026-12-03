# 临时共享演示

共享入口提供现有模拟数据的只读表单，不调用模型，不读取OpenAI API配置。原来的Run-Demo.ps1保持只监听本机7860；共享进程独立使用127.0.0.1:7861和Gradio HTTPS隧道，无需开放路由器入站端口。

## 启动与查看登录信息

在项目目录的PowerShell中执行：

```powershell
.\Run-SharedDemo.ps1
```

等待打印SHARE_READY。在另一个PowerShell终端进入项目目录，执行：

```powershell
.\Show-ShareAccess.ps1
```

显示最新保存的URL、用户名proposal和随机演示密码。把URL与演示密码发给需要试用的组员/老师即可，不要发送OpenAI API Key。此命令只显示最近保存的会话信息，不保证该链接仍在线。

登录信息以CurrentUser DPAPI密文保存在`%LOCALAPPDATA%\CampusVenueAssistant\share-session.dpapi`，仅当前用户访问；与`credentials.dpapi`完全分开。源码、日志和仓库不保存明文演示密码。每次启动生成新密码，链接也可能变化。

若PowerShell脚本受执行策略限制，可使用等价Python命令，无需修改系统策略：

```powershell
.\.venv\Scripts\python.exe -m scripts.share_demo
.\.venv\Scripts\python.exe -m scripts.share_demo --access
```

首次启动需要联网下载Gradio官方隧道客户端；Gradio检查其下载校验和。该共享启动器目前使用Windows DPAPI，仅供Windows主机运行，访问者不受操作系统限制。

## 停止和恢复

前台启动时按Ctrl+C；后台运行时执行：

```powershell
.\Stop-SharedDemo.ps1
```

共享进程收到停止请求后关闭Web服务和对应隧道，不影响原来的本地7860进程。重新运行Run-SharedDemo.ps1恢复，并重新获取地址和密码。该程序没有配置开机自启，也不改变电脑睡眠设置。

临时隧道的启动提示为最多一周、尽力提供服务，不是可用性保证。主机必须持续联网且程序运行；关机、休眠、关闭进程、隧道失效都会影响访问。保存的URL本身不代表服务仍运行。

## 10月23日前检查

1. 先在自己的浏览器通过公网URL登录，完成三个演示场景。
2. 用手机移动数据再测试一次，确认跨网络访问；也应在前台电脑/教室网络实测登录及查询。当前自动检查从开发电脑发起，经公网地址返回，不等同于独立校园网络测试。
3. 保持主机接电、网络稳定，避免演示期间休眠；不要临时重启共享程序。
4. 保留本地投屏或录像备份。若网页/登录遇到临时错误，先刷新再试；持续失败则切换备用，不假装成功。

## 可重复公网检查

```powershell
.\.venv\Scripts\python.exe -m scripts.check_shared_demo
```

该命令会通过最近保存的公网地址登录并执行模拟查询，不调用OpenAI API。失败会返回非零状态；成功写入忽略上传的`work/shared-validation.json`，不记录密码。

2026-10-21 16:27 UTC+08检查通过：HTTPS登录页、未登录的config/API拒绝访问、错误密码拒绝、登录后源码/数据库文件请求被拒绝、默认16个候选且C301第一、必须C且17:30结束无解、用户允许不限楼栋后B201/B203/B204、P001规则、三个已登录客户端同时查询分别返回16/0/3、数据库SHA256不变。

检查过程最初出现检查脚本误用政策字段`id`，已改为实际契约`clause_id`。一次并行创建客户端时登录请求失败，错误未包含HTTP状态，不能确定原因；随后独立登录返回200，最终检查采用先逐个建立三个登录会话、再同时查询，全部通过。不能据此声称三人同时登录的可靠性或课堂网络已经验证。

本地`python -m pytest -q --tb=short`：62 passed in 11.58s（2026-10-21）。共享相关新增测试覆盖强制认证、文件访问配置、DPAPI保存与损坏检测、停止文件路径校验。当前队列最多16个等待任务，每个事件默认并发2，适用于小组演示，不是公网大规模服务。

英文界面更新后，共享进程已重新启动，旧URL与密码失效。2026-10-21 16:32 UTC+08，`scripts.check_shared_demo`对新会话再次完成上述10项检查，结果已写入`work/shared-validation.json`。检查脚本已使用`Any building`和`duration`匹配英文界面。请始终用Show-ShareAccess.ps1读取最新会话。

源码：`scripts/share_demo.py`、`scripts/check_shared_demo.py`、`tests/test_share_demo.py`。Gradio文件入口阻止访问用户目录和项目文件；应用不提供文件上传/下载功能，关闭监控页面和Gradio额外MCP暴露。

官方参考：https://www.gradio.app/guides/sharing-your-app 。行为与参数也已对照本项目安装的gradio 6.30.0源码核对。
