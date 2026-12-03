# 内存即时回放 v0.1.0

需要提供 `PluginContext.begin_tile_replay()` 和 `start_ffmpeg()` 的 DD监控室CE 开发版，以及本体随附的 FFmpeg。支持单个播放格中可直接取流的 H.264 或 HEVC 直播。

1. 安装 `ddcut_replay-0.1.0.zip` 并在插件管理中启用，重启开发版。
2. 在正在播放的直播格里点右键，选择「开启内存即时回放」。等待第一个分段可用后，可在格子底栏拖动进度条。
3. 拖动时预览历史画面，松手后从目标位置继续播放。点「回直播」可回到直播。后台采集独立于进度条，回看期间仍在继续。
4. 点「时长」可查看每种选项的预估内存用量并保存。默认「自动（1 GB 预算）」，约 700 MB 分给压缩媒体，约 300 MB 作为播放、索引和临时缓冲的预估余量。码率按已采集的分段更新，缓存受媒体字节上限限制。在 6 Mbit/s 下自动档约保留 15 分钟。

插件通过本机环回接口把同一份压缩分段交给直播和历史播放。切换房间、重新解析源或关闭格子会结束当前回放会话。使用本体即时回放的格子需先关闭该功能，才能开启内存即时回放。

Windows 上的采集 FFmpeg 归主进程的 Job Object 管理，关闭回放会结束采集，主进程退出也会清理残余采集进程。

## 开发验证

```powershell
python tests/check_ddcut_replay.py --host ../DD_Monitor_CE
python tools/build_plugins.py --plugin ddcut_replay
python tests/check_packages.py --host ../DD_Monitor_CE --plugin ddcut_replay
```

本地合成媒体可以验证单路取流、回看寻址、回看期间缓存增长、设置选项和缓存淘汰。真实直播性能等待人工验收。
