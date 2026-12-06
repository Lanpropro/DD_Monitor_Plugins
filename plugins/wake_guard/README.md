# 防息屏 wake_guard v1.0

> 类型：插件说明 ｜ 状态：投稿候选 ｜ 适用版本：DD监控室CE 0.8 及以上 ｜ 更新：2026-12-06 ｜ 读者：用户、维护者

在软件运行期间阻止 Windows 自动关闭显示器或进入睡眠。常用于长时间观看直播、比赛或多路监控时，避免屏幕按电源计划自动熄灭。软件退出后恢复系统原本的息屏行为，不修改电源计划、不写注册表、不常驻后台进程。

## 功能与入口

- 插件启用后随宿主自动装载，没有独立窗口、按钮或设置项。
- 装载时申请一次 Windows 唤醒锁，之后每 60 秒在 GUI 线程重申一次，防止被其他程序的调用覆盖。
- 宿主退出时停止定时器并释放唤醒锁；即使异常退出，唤醒锁也会随调用线程结束被系统自动回收。
- 非 Windows 平台记录一条日志后跳过，不影响宿主运行。

## 兼容与依赖

- 最低本体版本：`0.8`（清单 `min_app_version`）。
- 支持系统：仅 Windows（调用 `ctypes.windll.kernel32.SetThreadExecutionState`）；其他平台装载后跳过。
- 宿主接口：`ddm.plugins.Plugin`、`ddm.plugins.EVENT_CLOSING`、`PluginContext.log/window`；定时器使用宿主自带的 PySide6。
- 第三方依赖：无。不下载文件、不启动子进程、不访问网络、不读写用户数据目录。

## 安装与卸载

在「设置 → 插件」导入候选 ZIP 并启用，重启软件后生效；也可把插件目录放入数据目录 `plugins_user/wake_guard/`。卸载插件或禁用后，下次启动即不再申请唤醒锁；当次运行可在插件管理里卸载以立即释放。

## 权限、隐私与运行时行为

- 系统权限：调用 Windows `SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)`，仅影响当前进程主线程的显示与系统休眠状态。
- 本地写入：无。插件不写配置、不写日志、不创建后台进程或服务。
- 网络访问：无。不使用账号、Cookie 或凭据。
- 运行时依赖：仅宿主自带的 PySide6 `QTimer` 与标准库 `ctypes`。

## 已知限制

- 唤醒锁是线程级状态。若宿主内其他插件在同一线程也使用 `SetThreadExecutionState`，彼此的状态可能互相覆盖；本插件退出时只会释放自己持有的那一次。
- 只能阻止 Windows 的自动息屏/睡眠，不能阻止屏保程序或显示器硬件自身的断电，也不能覆盖远程桌面、组策略强制锁屏等场景。
- 便携版与安装版均适用；实际插件目录以宿主「数据与存储」显示为准。
- 候选版本已完成 16 分钟静置播放的人工验收（未熄屏）；退出释放与禁用对照的具体观察、Windows 版本与截图留档待补。

## 验证

离线替身测试（不依赖真实宿主、不读写用户数据）：

```powershell
python tests/check_wake_guard.py --plugin plugins/wake_guard/plugin.py
python -m compileall -q plugins/wake_guard tests/check_wake_guard.py
python tests/check_contributing.py
git diff --check
```

`tests/check_wake_guard.py` 用替身注入 `PySide6.QtCore.QTimer`、`ddm.plugins` 与 `kernel32`，覆盖装载申请、定时重申、关闭事件仅标记、`on_unload` 在非 GUI 线程安全释放、重复卸载幂等以及非 Windows 跳过。真实电源计划与长时间播放表现需要人工验收，不能由离线测试推定通过。逐步操作、判定标准与记录模板见 [ACCEPTANCE.md](ACCEPTANCE.md)。

## 许可与来源

插件代码为原创，沿用仓库 LGPL-2.1 许可；图标为本插件自绘，无第三方素材。Windows API 用法参考微软公开文档 `SetThreadExecutionState`。插件 ZIP 由仓库打包工具附带仓库 `LICENSE` 与 `NOTICE.md`。
