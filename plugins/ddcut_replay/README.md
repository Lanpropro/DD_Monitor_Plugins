# 内存即时回放 v0.1.0

需要提供 `PluginContext.replace_wall_replay()`、`begin_tile_replay()` 和 `start_ffmpeg()` 的 DD监控室CE 开发版，以及本体随附的 FFmpeg。支持单个播放格中可直接取流的 H.264 或 HEVC 直播。

1. 安装 `ddcut_replay-0.1.0.zip` 并在插件管理中启用，重启开发版。
2. 打开侧栏的「直播回放」，选择一个正在播放的直播格并确认。此时后台开始缓存，直播格底栏显示原来的回放图标。
3. 点击格内回放按钮展开进度条。进度条位于原底栏上方，弹幕控件在原底栏。拖动时预览历史画面，松手后继续播放。点击「回直播」跳到最新位置，再点回放图标可收起进度条并继续采集。
4. 在侧栏「直播回放」面板或直播格右键的「内存回放时长…」调整时长。默认「自动（1 GB 预算）」，约 700 MB 分给压缩媒体，约 300 MB 作为播放、索引和临时缓冲的预估余量。码率按已采集的分段更新，缓存受媒体字节上限限制。在 6 Mbit/s 下自动档约保留 15 分钟。

插件装载后接管本体的即时回放，完整录像仍可使用。重新取流时保留侧栏选择，新流兼容时自动重新缓存，并恢复进度条的展开状态。播放栏隐藏时，回放按钮和进度条随它一起隐藏。停用插件后，本体即时回放按已有设置恢复。

Windows 上的采集 FFmpeg 归主进程的 Job Object 管理，关闭回放会结束采集，主进程退出也会清理残余采集进程。

## 开发验证

```powershell
python tests/check_ddcut_replay.py --host ../DD_Monitor_CE
python tools/build_plugins.py --plugin ddcut_replay
python tests/check_packages.py --host ../DD_Monitor_CE --plugin ddcut_replay
```

本地合成媒体可以验证单路取流、回看寻址、回看期间缓存增长、设置选项和缓存淘汰。真实直播性能等待人工验收。
