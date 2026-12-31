# 声音预录 · Audio Replay

**刚把一个直播间放上墙，还能回听上墙前的声音。**

声音预录与 VUP 雷达配合，将支持纯音频的墙外直播间最近一段声音缓存在内存里。上墙之后，通过 DD 原生即时回放就能在同一个进度条回听此前的声音。请仅对有权缓存、回听或保存的直播内容启用。

[下载最新版](https://github.com/NieR4ever/DDM-Audio-Replay/releases/latest) · [问题反馈](https://github.com/NieR4ever/DDM-Audio-Replay/issues) · [更新日志](CHANGELOG.md)

Windows | DD 监控室 CE 1.1.5 起，已适配 1.1.7 | MIT 开源

在 DD 1.1.7 中，纯音频段和视频段共用本格的回放倍速。暂停时可以换档，追上直播后恢复正常速度。

![声音预录的纯音频回放](docs/sound-only.png)

## 主要功能

- **最多 32 路墙外音频预录**：按 VUP 雷达当前排序选择已开播、未上墙的 B 站房间。
- **一条时间轴连接前后内容**：绿色为上墙前的声音，蓝色为 DD 原生画面和声音，灰色为缓存缺口。
- **没有画面时仍能回听**：纯音频段黑底提示；搭配弹幕浮窗历史可以显示当时已有的弹幕。
- **高能联动**：搭配高能雷达，在存在对应缓存时手动回看爆点或保存片段。

## 使用方法

先安装 [VUP 雷达 1.5.0+ ](https://github.com/NieR4ever/DDM-VUP-Radar)，并启用 DD 原生即时回放。

打开「VUP 雷达 → 监控设置 → 墙外监控」，开启声音预录，选择 1～32 路。需要回听时，将对应直播间放上墙，点击该格的即时回放按钮，拖动绿色进度区。若前后的缓存连续，声音段结束后可自动接到视频段。

想同步弹幕或高能提醒，可选装[弹幕浮窗历史 1.3.2+](https://github.com/NieR4ever/DDM-Danmaku-History)和[高能雷达 1.3.1+](https://github.com/NieR4ever/DDM-High-Energy-Radar)。

启用[画面墙空间音频 1.1.0+](https://github.com/NieR4ever/DDM-Spatial-Audio)后，绿色纯音频段可以跟随所在直播格定位。回听时使用 DD 自带的 libmpv 播放内存中的预录声音，无需再请求直播流。未启用空间定位或播放器不可用时自动使用原有的 Qt 播放方式。

## 常见问题

**为什么不是每一个直播间都有声音？** 仅支持平台提供纯音频的房间；不支持时跳过，路数是上限，不是保证值。

**不开 DD 即时回放也能回听吗？** 不能通过原生进度条回听。关闭 DD 即时回放时，预录可能仍占带宽；需要停止预录时，请在墙外监控明确关闭。

**会自动把文件保存到磁盘吗？** 不会。缓存随时间过期，退出清空，只有用户主动导出时才写入所选目录。

## 安装

1. 安装 [DD 监控室 CE](https://github.com/Lanpropro/DD_Monitor_CE/releases)。
2. 在 [Releases](https://github.com/NieR4ever/DDM-Audio-Replay/releases/latest) 下载 `local_audio_replay-*.zip`，不要下载 Source code。
3. 在 DD 的「设置 → 插件 → 装载插件」选择 ZIP，启用并重启。已有同 ID 的插件可以覆盖升级。

<details>
<summary>权限、数据与开发说明</summary>

权限：网络、文件系统、设置、子进程、画面墙。必选前置 VUP 雷达 1.5.0+；仅请求纯音频流，不请求视频以提取音轨。缓存跟随 DD 即时回放时长，无法读取时默认 180 秒，所有房间合计不超过 192 MiB。导出时使用本机 FFmpeg。

墙外爆点回看需用户请求上墙，墙满时选择替换位置；未形成原生回放源则提示失败。弹幕按已有接收时间同步，缺失时仅显示纯音频提示。

停用并重启后确认功能已停止，卸载前请保留需要的本地文件；已导出文件及 DD 保存的偏好可能保留。

[开发与测试](CONTRIBUTING.md) · [第三方声明](NOTICE.md) · [安全反馈](SECURITY.md)

</details>

## 反馈

欢迎在 [Issues](https://github.com/NieR4ever/DDM-Audio-Replay/issues) 提交问题和建议。请注明 DD 和插件版本、复现步骤，不要上传账号、Cookie、直播地址或未脱敏的日志。

作者：NieR4ever · [MIT License](LICENSE)
