# 画面墙空间音频 · Spatial Audio

**左边的直播间，从左边听到；右边的直播间，从右边听到。**

同时听多个主播说话时，画面墙空间音频将每路直播的声音按直播格的位置分布。即使不一直盯着屏幕，也更容易凭声音判断是哪一格在说话。

[下载最新版](https://github.com/NieR4ever/DDM-Spatial-Audio/releases/latest) · [问题反馈](https://github.com/NieR4ever/DDM-Spatial-Audio/issues) · [更新日志](CHANGELOG.md)

Windows | DD 监控室 CE 1.1.5 起，已适配 1.1.7 | MIT 开源

在 DD 1.1.7 开启无感切换后，新旧播放器在声音交接期间沿用同一格的位置。全屏时该格居中，退出后恢复原位。

## 主要功能

- **即时回放跟随直播格**。换房、回看和返回直播时，声音都来自当前格子。搭配[声音预录 1.7.0+](https://github.com/NieR4ever/DDM-Audio-Replay)，绿色纯音频段也支持定位。
- **声音随位置移动**：交换直播格或调整布局后，声源随当前格子位置更新。
- **耳机空间定位**：HRTF 模拟上下左右方向；实际高度定位效果因人而异。
- **音箱模式**：根据画面位置调整左右声道，适合普通双声道音箱。
- **自定义强度和增益**：空间定位强度可调，独立增益范围 -12～+12 dB。
- **全屏自动居中**：单格全屏时声音移到正前方，其他格保留原声位；退出后按整体布局重新计算。

## 使用方法

安装重启后，在功能中心打开「画面墙空间音频」，启用空间定位。

| 设备 | 推荐模式 |
| --- | --- |
| 耳机 | HRTF（默认强度 85%） |
| 双声道音箱 | 左右声道 |

打开两格以上的声音，调整位置和空间定位强度，听听左右区别。定位感太强时降低强度；需要更响或更轻时可以调增益。

## 常见问题

**为什么增益设置没有生效？** 开启 DD 原生音量均衡后，由 DD 接管增益与限幅，关闭均衡后插件恢复自己的增益。

**为什么某一路没有空间定位？** 如果为该路手动选择了左右声道，手动设置优先，插件会让出该路控制。单格全屏时该格声音自动居中。

**会修改直播格的音量或静音设置吗？** 不会，也不会额外拉流或录音。

## 安装

1. 安装 [DD 监控室 CE](https://github.com/Lanpropro/DD_Monitor_CE/releases)。
2. 在 [Releases](https://github.com/NieR4ever/DDM-Spatial-Audio/releases/latest) 下载 `wall_spatial_audio-*.zip`，不要下载 Source code。
3. 在 DD 的「设置 → 插件 → 装载插件」选择 ZIP，启用并重启。已有同 ID 的插件可以覆盖升级。

<details>
<summary>权限、数据与开发说明</summary>

权限：设置、文件系统、播放。使用宿主播放器音频滤镜和随包 KEMAR 数据，只保存音效配置，不请求网络、不记录媒体。关闭插件时只移除自身的滤镜。

HRTF 使用 MIT Media Lab Bill Gardner 与 Keith Martin 1994 年 KEMAR 测量数据。参考 [KEMAR 数据](https://sound.media.mit.edu/resources/KEMAR.html) 与 [SOFA 数据](https://sofacoustics.org/data/database/mit/mit_kemar_normal_pinna.sofa)。统一双耳频响校正改善音色；插件限幅不做自动增益。启用原生均衡时先空间定位，再由 DD 响度/增益/限幅处理。

停用并重启后确认功能已停止，卸载前请保留需要的本地文件；已导出文件及 DD 保存的偏好可能保留。

[开发与测试](CONTRIBUTING.md) · [第三方声明](NOTICE.md) · [安全反馈](SECURITY.md)

</details>

## 反馈

欢迎在 [Issues](https://github.com/NieR4ever/DDM-Spatial-Audio/issues) 提交问题和建议。请注明 DD 和插件版本、复现步骤，不要上传账号、Cookie、直播地址或未脱敏的日志。

作者：NieR4ever · [MIT License](LICENSE)
