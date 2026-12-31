# 弹幕浮窗历史 · Danmaku History

**刚打开弹幕浮窗，就能看到大家刚才在聊什么。**

弹幕浮窗历史给 DD 的弹幕浮窗补上最近的文字弹幕。打开浮窗之前收到的内容不用从零开始看。

[下载最新版](https://github.com/NieR4ever/DDM-Danmaku-History/releases/latest) · [问题反馈](https://github.com/NieR4ever/DDM-Danmaku-History/issues) · [更新日志](CHANGELOG.md)

Windows | DD 监控室 CE 1.1.5 起，已适配 1.1.7 | MIT 开源

DD 1.1.7 的进房历史来自平台，浮窗还可以补入本机收到的实时弹幕。墙外订阅与其他插件共用 32 个房间名额。同一房间可以共享，名额不足时会自动重试。

## 主要功能

- **打开即看到历史**：补入最近 3 分钟、最多 30 条文字弹幕，然后继续正常实时更新。
- **不同房间互不混淆**：只显示该直播间的历史，继续沿用 DD 的弹幕屏蔽规则。
- **墙外订阅**：搭配 [VUP 雷达](https://github.com/NieR4ever/DDM-VUP-Radar)，可额外监听按雷达排序的墙外开播房间，最多 32 路。
- **插件联动**：为[高能雷达](https://github.com/NieR4ever/DDM-High-Energy-Radar)提供墙外弹幕事件，为[声音预录](https://github.com/NieR4ever/DDM-Audio-Replay)提供对应时间的弹幕。

## 使用方法

从 DD 功能中心打开插件，启用「历史补入」。在已连接弹幕的直播间打开浮窗即可查看历史，无需手动刷新。

墙内历史可独立使用。若想启用墙外订阅，需要 VUP 雷达 1.3.0+；推荐 VUP 雷达 1.5.0+、声音预录 1.6.0+，便于共同调整路数。若声音预录为 0 但仍想监听弹幕，取消「跟随声音预录路数」。

## 常见问题

**为什么打开浮窗时还是没有历史？** 插件只能保存已经收到的弹幕，不能补抓启用前或未建立连接时的消息。若墙内房间未连接弹幕，需要先启用对应功能。

**能一直保存弹幕吗？** 不能。历史保存在内存，仅用于即时查看及联动回放，关闭历史或卸载后会清空。

## 安装

1. 安装 [DD 监控室 CE](https://github.com/Lanpropro/DD_Monitor_CE/releases)。
2. 在 [Releases](https://github.com/NieR4ever/DDM-Danmaku-History/releases/latest) 下载 `danmaku_history-*.zip`，不要下载 Source code。
3. 在 DD 的「设置 → 插件 → 装载插件」选择 ZIP，启用并重启。已有同 ID 的插件可以覆盖升级。

<details>
<summary>权限、数据与开发说明</summary>

权限：网络、设置、弹幕。默认启用墙外订阅时复用 CE 已有连接，缺少时每秒最多新建一个客户端；离榜、上墙、停用或卸载时停止额外订阅。

历史浮窗每间最多 30 条、180 秒。另为回放保留最近 180 秒全局最多 16,000 条弹幕事件（内存），按接收时间定位并复用屏蔽规则。高能统计不受浮窗 30 条上限限制。

停用并重启后确认功能已停止，卸载前请保留需要的本地文件；已导出文件及 DD 保存的偏好可能保留。

[开发与测试](CONTRIBUTING.md) · [第三方声明](NOTICE.md) · [安全反馈](SECURITY.md)

</details>

## 反馈

欢迎在 [Issues](https://github.com/NieR4ever/DDM-Danmaku-History/issues) 提交问题和建议。请注明 DD 和插件版本、复现步骤，不要上传账号、Cookie、直播地址或未脱敏的日志。

作者：NieR4ever · [MIT License](LICENSE)
