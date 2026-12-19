# DDCut 工作区 MCP

在 Windows 上，从 MCP 客户端查看「录制与切片」的实际界面，检查控件，并用已导入的本地视频完成一次剪辑。目标实例由 PID 指定。插件使用当前 Windows 用户的本地管道，客户端通过标准输入输出启动服务。

## 安装与注册

在 PowerShell 中运行以下命令。这里的插件仓库和本体仓库是本机日常使用的目录。其他安装位置请替换这两个路径。

```powershell
$pluginRepo = 'F:\CodexAppManager\Code\DD_Monitor_Plugins'
$hostRepo = 'F:\CodexAppManager\Code\DD_Monitor_CE'
$mcpEnv = Join-Path $env:LOCALAPPDATA 'DDCut\mcp-venv'
py -3.11 -m venv $mcpEnv
$mcpPython = Join-Path $mcpEnv 'Scripts\python.exe'
& $mcpPython -m pip install -r (Join-Path $pluginRepo 'tools\ddcut_mcp\requirements.txt')
codex mcp add ddcut-replay -- $mcpPython (Join-Path $pluginRepo 'tools\ddcut_mcp\server.py')
```

确认本体已安装并启用带 MCP 支持的 DDCut 插件。在同一个 PowerShell 中设置环境变量，然后启动要检查的实例。已经打开的实例会保留启动时的环境。

```powershell
$env:DDCUT_REPLAY_MCP = '1'
& (Join-Path $hostRepo 'run.cmd')
```

在已加载 `ddcut-replay` 服务的 MCP 客户端调用 `list_instances()`。选择目标 PID，后续每次调用都传入该 PID。空列表表示当前未发现已启用 DDCut MCP 的进程。工作区关闭时，`get_state(pid)` 返回 `page="closed"`，调用 `open_page(pid, "home")` 即可进入总览。

## 检查界面

| 工具 | 操作 |
| --- | --- |
| `open_page(pid, page)` | 用 `home`、`library`、`projects`、`editor`、`cover`、`inputs`、`settings` 打开对应页面。`projects` 是工程列表，`editor` 打开最近工程，首次使用会新建。`tasks` 和 `close_tasks` 展开或收起当前页的后台任务面板。 |
| `get_state(pid)` | 读取当前页面、素材标题和最近任务。设置打开时，`sections` 列出分类和子页，`selected` 返回当前两级索引。 |
| `settings_section(pid, category, section)` | 在已打开的插件设置中按索引切换分类和子页。所有索引从 0 开始。 |
| `capture_page(pid)` | 在 MCP 客户端返回当前插件页面或设置窗的 PNG 图像。用于核对实际排布、字号、颜色和选中态。 |
| `inspect_controls(pid)` | 返回可检查控件的类名、Qt 样式名、标签、可用状态及相对窗口的位置和大小。配合截图检查自绘内容。 |
| `inspector_tab(pid, index)` | 在素材预览或工程编辑器切换检查器页签。 |
| `open_material(pid, index, "quick")` | 在总览的快捷回看面板载入已有素材。索引来自 `get_state(pid).materials`，载入后 `quick_ready` 为真。 |
| `scroll_recent_materials(pid, delta, unit="notches")` | 在已打开总览的最近素材列表中滚动。负数向下，正数向上。`notches` 表示滚轮刻度，`pixels` 表示触控板逻辑像素。返回滚动前后的 `before`、`after`，上下限 `minimum`、`maximum`，以及 `single_step`、`page_step`、`row_height`，单位均为逻辑像素。 |
| `press_control(pid, "chat_options")`、`press_control(pid, "cut_options")` | 在素材预览打开弹幕快捷设置或切片导出选项。可用 `inspect_controls` 和 `capture_page` 检查弹窗，再调用 `open_page(pid, "dismiss")` 收起。 |

## 实测预览和拖动时间尺

在「素材预览」或「剪辑工程」载入同一份本地素材，保持窗口尺寸、缩放和播放速度一致。播放时调用 `capture_preview_performance(pid, 8)` 记录 8 秒。暂停后调用 `capture_preview_performance(pid, 8, True)`，工具会从当前可见媒体刻度的 20% 处按下左键，移动 20 步到 70% 处并松开，走页面自身的拖动和定位逻辑。每次可采集 2 至 30 秒。页面关闭、切换素材或拖动时打开弹窗，采样将提前结束，原因见 `status`。

- `heartbeat` 是界面线程 16 毫秒定时器的观测间隔，包含 P95、最长间隔和间隔达到 50 毫秒的次数。
- `samples` 每约 200 毫秒记录一次。播放器通过异步属性通知提供播放时钟、帧序号估值、视频帧的 SMPTE 时间码估值、解码和输出丢帧累计数及缓存状态。首条样本可能正在等待属性通知。工程页只观察当前主视频片段的源播放器，跨片段的累计数应分开比较。
- 工程页的 `composed`、`overlay_submitted` 分别统计采样器观察到的新合成图像和已提交给本体播放器的画面。播放器提交就绪帧后，`last_ready_overlay_s` 记录对应的工程时间。显示器刷新率和实际扫描输出时间均不可从该接口读取。
- `drag` 中的 `target_s` 是松键目标。工程的 `target_overlay_ready_before_release` 表示松手前已观察到目标附近的就绪帧；`target_overlay_submitted_ms_after_release` 记录松手后首次观察到目标附近新就绪帧提交的延迟。两项按工程帧时长匹配。素材页的 `playback_restart_ms_after_release` 记录松手后首次观测到的 libmpv 播放恢复事件。当前 libmpv 未提供素材画面的显示时间戳，无法取得的结果保留空值。

需要定位素材页弹幕回调内的耗时时，可在启动同一测试实例前设 `DDCUT_REPLAY_TRACE=1`，对照该实例数据目录中的 `ddcut_replay/danmaku-capture.jsonl`。文件按秒列出最慢一次回调中播放器读时钟、位置通知、普通弹幕、SC 和提交叠层的分段耗时。

## 从素材剪出一段 MP4

准备一段至少 6 秒的本地视频。以下是 MCP 工具调用顺序，`pid` 表示上一步选定的数字。

1. 调用 `open_page(pid, "home")`，再调用 `import_material(pid, "D:/Videos/sample.mp4")`，把示例路径换成本机视频的绝对路径。轮询 `get_state(pid)`，等到 `page="review"` 且 `ready=true`。素材已入库时，也可按 `materials` 的索引调用 `open_material(pid, index)`。
2. 调用 `inspector_tab(pid, 0)` 打开「选区」。调用 `seek(pid, 1.0)`，等到 `get_state(pid).player_position` 接近 1 秒，再调用 `press_control(pid, "in")`。同样定位到 5 秒后调用 `press_control(pid, "out")`。用 `get_state(pid).points` 核对入点和出点。需要标记时调用 `press_control(pid, "mark")`。
3. 调用 `press_control(pid, "add_range")` 保存选区，检查 `get_state(pid).ranges` 后调用 `press_control(pid, "create_project")`。等到 `page="editor"` 并确认 `clips` 至少为 1。
4. 调用 `select_clip(pid, 0)` 选中第一段，`seek(pid, 2.0)` 定位到工程的第 2 秒，调用 `press_control(pid, "split")`。确认 `clips` 增至 2。可用 `play` 播放或暂停预览，用 `undo` 和 `redo` 撤销或重做。
5. 依次调用 `press_control(pid, "save")` 和 `press_control(pid, "export")`。导出返回 `job` 和 `output`。在 `get_state(pid).jobs` 中按该任务 ID 跟踪，直到 `state="done"` 再打开 `output` 指向的 MP4。每次调用导出都会在插件数据目录的 `exports` 下创建一个新文件。

编辑命令要求对应按钮可见且可用。若返回 `control-unavailable`，查看截图和控件状态，检查检查器是否展开、选区是否有效或轨道是否选中了片段。导航和后台任务接受请求后可能仍在载入，以下一步所需的页面或任务状态作为完成标志。
