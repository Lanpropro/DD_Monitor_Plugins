## 插件与用途

- 插件 ID、名称、版本：`wake_guard`、防熄屏、1.0
- 新插件 / 更新已有插件：新插件（首发）
- 使用场景、主要功能及操作入口：长时间观看直播、比赛或多路监控时，Windows 电源计划会在 2 分钟左右关闭显示器，而本软件不像其他播放器那样阻止息屏。本插件在软件运行期间申请 Windows 唤醒锁阻止自动息屏/睡眠，退出后自动恢复。插件随宿主装载，无独立窗口、按钮或设置项。
- 作者、源码仓库、许可证及第三方依赖声明：作者 `Ding3L`；源码来自本 PR，无其他源码仓库；原创代码沿用仓库 LGPL-2.1，图标为自绘，无第三方素材或运行时依赖。Windows API 用法参考微软公开的 `SetThreadExecutionState` 文档。

## 兼容性与权限

- 最低本体版本、所需宿主接口、支持系统：清单 `min_app_version` 为 `0.8`；使用 `ddm.plugins.Plugin`、`ddm.plugins.EVENT_CLOSING`、`PluginContext.log/window` 与宿主 PySide6 `QTimer`；仅 Windows 生效，其他平台记录日志后跳过。
- 网络访问的服务、账号或凭据使用方式：无网络访问，不使用账号、Cookie 或任何凭据。  
- 卸载、退出收尾及已知限制：宿主退出时先收到 `app.closing` 并标记，再由 GUI 线程的 `on_unload` 停止定时器并释放唤醒锁，避免跨线程操作 QTimer 或释放错误线程的锁；线程结束时系统也会自动回收。插件不修改电源计划或注册表。限制：唤醒锁是线程级状态，同线程其他代码的同类调用可能互相覆盖；不能阻止屏保或显示器硬件断电，也不能覆盖远程桌面或组策略锁屏。

## 验证与验收

- [x] 自动测试命令、结果与未覆盖范围：在投稿素材目录执行 `python tests/check_wake_guard.py --plugin plugins/wake_guard/plugin.py` 与 `python -m py_compile plugins/wake_guard/plugin.py tests/check_wake_guard.py`，2026-12-06 全部通过（10 项 PASS + ALL PASS）。测试用替身注入 `PySide6`、`ddm.plugins` 与 `kernel32`，覆盖装载申请、定时重申、关闭事件仅标记、卸载释放与幂等、非 Windows 跳过。**未覆盖**：真实 PySide6 事件循环、真实 Windows 事件循环以外的电源管理细节、多插件同线程共存。长时间播放与人工观感由下列人工验收覆盖。
- [x] 人工验收步骤、预期结果、截图或录屏：2026-12-06 在作者环境按 `plugins/wake_guard/ACCEPTANCE.md` 完成，**结论通过**。电源方案为「高性能」，关闭显示器 AC=120 秒 / DC=60 秒，交流下睡眠为「从不」；`powercfg /requests` 的 `DISPLAY` 段列出 `DD监控室CE.exe`，确认唤醒锁生效（同段另有火绒 `HipsDaemon.exe` 常驻请求，与本插件无关）。播放静置 **16 分钟**（超过 10 分钟要求、覆盖多个 2 分钟超时周期）屏幕未熄灭，核心验收项通过。退出收尾：退出 DD监控室后、打开虎牙客户端之前，屏幕按电源计划正常熄灭，证明插件退出后释放唤醒锁、系统息屏行为恢复原样。补充对照：之后执行 `powercfg /requests`，`DISPLAY` 段没有本体进程（只有虎牙 PC 客户端自带的 "Video Wake Lock"），与装载时对比再次确认该段进程来自本插件且已释放；虎牙的锁是退出之后才出现的，与插件无关。禁用插件运行对照、Windows 版本与截图/录屏待作者补充；本体版本 1.1.1（便携版）。
- [x] 候选 ZIP 下载地址、对应源码提交、文件大小和 SHA256：本地候选包 `dist/wake_guard-1.0.zip`，20,795 字节，SHA-256 `7de562e13454acffee9efc586b08abf83a30c42b3bf3a8e0f011cf4f59ed9e52`，按仓库 `tools/build_plugins.py` 的包结构打包（包内含 `plugin.json`、`plugin.py`、`icon.png`、`README.md`、`ACCEPTANCE.md`、`LICENSE`、`NOTICE.md`）。源码提交 SHA：`410fd691be30c22eedd8f26bd74eee905d80bbc6`；候选 ZIP 下载地址将在推送分支后补填。
- [x] 插件源码位于 `plugins/wake_guard/`，清单包含作者与兼容要求
- [x] 已提供许可证、依赖及权限说明，没有提交个人配置或凭据
- [x] 安装包与候选源码一致，未把整个仓库的 Source code ZIP 当安装包（本地候选包已核对包内文件清单，公开链接待上传后补）
- [x] 人工验收通过后已更新 `docs/changes/wake_guard.md`；自动测试与人工验收分开记录

## 发布状态

候选包用于审查，不等于官方发布。先经维护者验收并集成源码，再按贡献指南核对标签和附件；正式发布由维护者操作，不由本 PR 自动触发。本 PR 仅面向 `develop`，不涉及标签、Release 或官网。
