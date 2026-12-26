# 画面墙空间音频

让声音跟随直播格的位置，听出哪位主播在说话。耳机支持上下左右定位，音箱支持左右定位，单格全屏时声音自动居中。

**作者**　Nier4ever

耳机选择 HRTF，音箱选择左右声道。启用 DD 音量均衡后由 DD 接管增益与限幅，关闭均衡后插件增益恢复。

**适配 DD 监控室 CE 1.1.5 · Windows · MIT**

## 安装与升级

独立使用。依赖宿主播放器滤镜和随包 KEMAR 数据，手动选择声道时让出处理。

从 [Releases](https://github.com/Nier4ever/DDM-Spatial-Audio/releases) 下载 `wall_spatial_audio-1.0.11.zip`，在 DD 设置的插件页装载 ZIP、启用并重启。已有同 ID 的版本可覆盖升级。

## 权限与数据

读取内置声学数据，对 DD 播放器应用音频滤镜。只保存音效设置，不请求网络。

仅读取画面布局并管理自己的播放滤镜。不建立网络连接，不录音，不更改播放器音量和静音。

## 验收与卸载

在两个直播格打开声音，启用空间定位。检查左右声位，单格全屏时声音应居中。 停用后重启，确认入口或对应功能消失。卸载前保留需要的本地缓存。DD 管理的偏好和已导出文件可能保留。

[反馈问题](https://github.com/Nier4ever/DDM-Spatial-Audio/issues) · [开发说明](CONTRIBUTING.md) · [更新日志](CHANGELOG.md) · [第三方声明](NOTICE.md)

请勿提交账号、Cookie、直播地址或未脱敏的日志。

## 使用说明


修复状态刷新时重复累加文字留白导致面板不断增高的问题。

窗口按文字换行预留高度。显示 DD 均衡接管、手动声道跳过和 HRTF 回退提示。

单个直播格全屏时，耳机模式将声源移到正前方，音箱模式取消左右偏移。其他格保留原来的声位，退出全屏后按当前布局重新定位。手动声道优先。

适配耳机图标、滑杆、状态提示与重置按钮。 界面跟随 DD 明暗主题。

独立使用。依赖宿主播放器滤镜和随包 KEMAR 数据，手动选择声道时让出处理。

耳机选择 HRTF，音箱选择左右声道。启用 DD 音量均衡后由 DD 接管增益与限幅，关闭均衡后插件增益恢复。

开启 DD 音量均衡时，先做空间定位，再由原生响度计、增益和限幅器处理。插件增益暂时停用，关闭均衡后恢复原值。

播放器和滤镜配置未变化时，每两秒复核一次滤镜状态。切换布局或设置后及时更新。
Default HRTF headphones, strength 85%. Left/right stereo speaker mode available. Visible wall geometry follows swaps. A labelled native playback filter; no additional streams, recording, saved media or changes to mute/volume. Explicit manual channel settings take precedence. Disable to remove only the plugin filter. Headphone elevation perception varies by listener.
KEMAR HRTF measurements: Bill Gardner and Keith Martin, MIT Media Lab, 1994. Data free without restrictions provided authors are credited. Source: https://sound.media.mit.edu/resources/KEMAR.html ; SOFA: https://sofacoustics.org/data/database/mit/mit_kemar_normal_pinna.sofa

1.0.1: Common measured frequency-response correction for KEMAR HRTF (equal EQ on both ears); restores bass and speech, reduces harsh 2–5 kHz peaks. Zero-phase timestamp compensation, peak limiter without automatic gain. Existing spatial controls unchanged.

1.0.2: Freeze wall slot positions during single-tile fullscreen; restore normal geometry on exit. Separate saved -12 to +12 dB playback gain, default 0 dB, with peak limiting. Native mute and volume unchanged.
