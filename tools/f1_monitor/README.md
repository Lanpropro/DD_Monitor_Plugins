# F1 Play 实播诊断

F1 使用独立的本机 MCP 管道。只有在环境变量 `DDM_F1_MONITOR=1` 下打开 F1 页面时才监听，同一 Windows 用户通过 PID 选择实例。日常启动时默认关闭。

## 启动双路验收

在插件仓库用宿主的 Python 执行以下命令。`--host` 指向日常宿主根目录，`--output` 指向本次验收的证据目录。

```powershell
python tools/build_plugins.py --plugin f1_play
python tools/f1_monitor/live_trial.py --host ../DD_Monitor_CE --output work/f1-live-trial
```

启动器从日常配置中选择 F1 当前保存的一条 IPTV 主路和一条 B 站或斗鱼副路。窗口使用临时插件目录与配置，载入候选包以及宿主 `results/plugins` 中的比赛二路 2.1 和对应平台包，通过侧栏房间卡进入播放。可从证据目录的 `state.json` 读取 PID。状态 `ready` 表示主路已播放，并且对比面板已显示副路帧。在同一目录创建名为 `STOP` 的空文件可正常退出。

要改用关注列表中的组合，可在启动命令末尾追加 `--followed-peer 房间标识`。B 站使用数字房号，斗鱼使用 `douyu:数字房号`。启动器要求该副路已经关注，且关注列表中恰有一条 IPTV，将这条 IPTV 设为本次主路。

双央视清流可指定 `--cctv-feeds 主路编号 副路编号`，例如 `--cctv-feeds 6 7`。编号来自 IPTV Play 1.1 的预设（1–15、19–28），两路须不同。该模式直接在临时工作区建立两张预设卡片，无需读取日常配置。主路使用 libmpv，副路使用比赛二路的解码器。节目单的在播标记、媒体分片可读和播放器持续出画需分别核对。[央视体育节目单](https://sports.cctv.com/epg/)

## MCP 测量

在 MCP 客户端中以 stdio 启动 `python tools/f1_monitor/server.py`。解释器需要支持 Windows 命名管道的 asyncio 事件循环及 MCP Python SDK。项目开发机可使用宿主的 `work/match-monitor-venv/Scripts/python.exe`。

- 先用 `list_instances`、`get_state` 和 `list_visible_buttons` 核对 PID、播放后端、当前主路及可用控件。来源索引从零开始。
- `get_state.linked_clock` 记录最近一次工作区呈现时钟 `presentation_clock` 及采样距今秒数 `age_s`。主路的 `native_position` 是 libmpv 媒体位置，`native_scene` 是映射后的工作区时间。切源或重连时结合 `native_epoch` 区分会话。
- `linked_clock.rows` 与来源行顺序一致。将所需帧时间 `target` 与当前缓存区间 `history_bounds` 对照，`ahead_s` 为目标减去缓存尾部的秒数，正值表示目标超前。`arrival_age_s` 表示距上次收到视频帧的秒数。连续读取 `telemetry_target` 与 `telemetry_frame` 可核对遥测请求和实际取帧进度。暂时取不到的指标为 `null`。
- 用 `start_playback_sample` 开始 1–60 秒采样，用 `get_playback_sample` 读取结果。libmpv 分段中的显示和解码掉帧需用同段末值减初值。播放位置取自工作区已有的时钟观测。计数不可用时为 `null`。
- 在两个状态间切换按钮后，用 `get_button_timings` 按序号读取新事件。分别查看处理函数耗时、到下一次事件循环和首绘的耗时。面板探测会关闭本次打开的窗口。部分按钮隐藏后没有下一次按钮绘制。
- `get_picture_state` 和 `get_crop_layout` 可以核实选区数量、布局、帧时间及独立关闭。异步打开 IPTV 框选后需等 `crop_editor` 就绪。测试后对照初始行状态、偏移和主路复原。
- 使用 `picture_action(replay_back, value=6)` 操作真实滑条，使用 `return_live` 操作返回按钮。`native_replay` 的 `cache_ranges` 是 libmpv 媒体秒，`ranges` 和 `cursor` 是工作区回看的时间轴。请在 `seek_pending` 结束后对照实际主路位置、副路帧及遥测帧，再判断跳转效果。
- 使用 `set_race_toggle(automatic)` 切换自动对齐，`get_picture_state.alignment` 返回取样数和副路匹配结果。`picture_action(clock_open)` 和 `clock_close` 可用于核对计时器取帧。异节目实测应核对偏移保持。
- 在新建双源验收实例报告 `ready` 后，可调用一次 `probe_trial_row_buttons(pid)`。它打开 IPTV 主路的「选择对照区域」，提交真实框选并观测对照卡的帧是否推进。接着切换主画面，从临时 F1 工作区移出 IPTV，再从侧栏加入并检查双路恢复。返回值包含按钮实例号、点击耗时和恢复结果。

真实发送弹幕、礼物和账号操作没有 MCP 命令。不同赛事画面的双路可验证控制与卡顿；对齐精度需要同一场景的独立验收。
