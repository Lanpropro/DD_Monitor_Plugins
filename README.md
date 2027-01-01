<div align="center">

<img src="docs/assets/dd-starry-night.png" alt="DD监控室CE 蓝灰发助手抱着小电视" width="320">

# DD监控室CE · 插件


[![DD监控室CE](https://img.shields.io/badge/DD监控室CE-插件扩展-5cd6ff)](https://github.com/Lanpropro/DD_Monitor_CE)
[![许可](https://img.shields.io/badge/License-LGPL--2.1-blue.svg)](LICENSE)

**[下载插件](https://github.com/Lanpropro/DD_Monitor_Plugins/releases) · [安装与更新](#安装与更新) · [下载本体](https://github.com/Lanpropro/DD_Monitor_CE/releases/latest)**

[直播平台](#直播平台) · [功能插件](#功能插件) · [反馈问题](#反馈问题) · [开发示例](https://github.com/Lanpropro/DD_Monitor_Plugin_Template) · [投稿插件](CONTRIBUTING.md#独立仓库投稿) · [界面设计](https://github.com/Lanpropro/DD_Monitor_CE/blob/0f4651bb442b1723859f27204d1ff775c328a868/docs/features/interface-design.md) · [开发与贡献](#开发与贡献)

</div>

## 直播平台

按需安装，各平台可单独更新。点击平台名称查看使用说明，手动下载前请核对该版本要求的最低本体版本。

| 平台 | 功能 | 维护 | 下载 |
| --- | --- | --- | --- |
| <img src="plugins/huya_live/icon.png" alt="" width="20" height="20"> [虎牙直播](plugins/huya_live/README.md) | 直播播放、画质选择、账号关注、弹幕互动 | [@Lanpropro](https://github.com/Lanpropro) | [v1.0.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/huya-live-v1.0.1) |
| <img src="plugins/douyu_live/icon.png" alt="" width="20" height="20"> [斗鱼直播](plugins/douyu_live/README.md) | 直播播放、画质选择、账号关注、弹幕互动、礼物互动 | [@Lanpropro](https://github.com/Lanpropro) | [v1.0.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/douyu-live-v1.0.1) |
| <img src="plugins/douyin_live/icon.png" alt="" width="20" height="20"> [抖音直播](plugins/douyin_live/README.md) | 直播播放、画质选择、账号关注、官网弹幕输入 | [@Lanpropro](https://github.com/Lanpropro) | [v1.1.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/douyin-live-v1.1.1) |
| <img src="plugins/twitch_live/icon.png" alt="" width="20" height="20"> [Twitch直播](plugins/twitch_live/README.md) | 公开直播播放、画质选择、账号关注 | [@Lanpropro](https://github.com/Lanpropro) | [v1.0.2](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/twitch-live-v1.0.2) |
| <img src="plugins/youtube_live/icon.png" alt="" width="20" height="20"> [YouTube直播](plugins/youtube_live/README.md) | 公开直播播放、画质选择、账号关注 | [@Lanpropro](https://github.com/Lanpropro) | [v1.1.2](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/youtube-live-v1.1.2) |
| <img src="plugins/chzzk_live/icon.png" alt="" width="20" height="20"> [CHZZK直播](plugins/chzzk_live/README.md) | 公开直播播放、画质选择、弹幕观看 | [@Lanpropro](https://github.com/Lanpropro) | [v1.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/chzzk-live-v1.1) |
| <img src="plugins/qie_live/icon.png" alt="" width="20" height="20"> [企鹅体育](plugins/qie_live/README.md) | 公开直播播放、画质选择、只读弹幕 | [@Lanpropro](https://github.com/Lanpropro) | [v1.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/qie-live-v1.1) |
| <img src="plugins/tencent_video_live/icon.png" alt="" width="20" height="20"> [腾讯视频直播](plugins/tencent_video_live/README.md) | 公开直播播放、画质选择、赛前导入 | [@Lanpropro](https://github.com/Lanpropro) | [v1.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/tencent-video-live-v1.1) |

<details>
<summary>旧版组合包与迁移</summary>

国内、海外组合包已停止维护，仅供旧版本兼容使用。新用户请安装上表中的独立插件。

已安装组合包的用户可以逐个平台迁移。配套本体保留原有账号、关注、房间 ID 和分组，并让独立包接管对应平台。详细步骤见[迁移与回滚说明](docs/development/platform-packages.md)。

| 兼容组合包 | 平台 | 维护 | 下载 |
| --- | --- | --- | --- |
| [国内直播平台](plugins/domestic_live/README.md) | <img src="docs/assets/platforms/huya.png" alt="虎牙" width="20" height="20"> <img src="docs/assets/platforms/douyu.png" alt="斗鱼" width="20" height="20"> <img src="docs/assets/platforms/douyin.png" alt="抖音" width="20" height="20"> | [@Lanpropro](https://github.com/Lanpropro) | [v2.0](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/domestic-live-v2.0) |
| [海外直播平台](plugins/global_live/README.md) | <img src="docs/assets/platforms/twitch.png" alt="Twitch" width="20" height="20"> <img src="docs/assets/platforms/youtube.png" alt="YouTube" width="20" height="20"> | [@Lanpropro](https://github.com/Lanpropro) | [v1.2](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/global-live-v1.2) |

</details>

## 功能插件

标有 Preview 的插件为预览版，可能会存在使用问题和经常性更新修复，使用前请先查看对应的发布说明。

| 插件 | 功能 | 作者与维护 | 下载 |
| --- | --- | --- | --- |
| <img src="plugins/high_energy_radar/icon.png" width="24" alt=""> [高能雷达 · 弹幕爆点](plugins/high_energy_radar/README.md) | [社区插件](https://github.com/NieR4ever/DDM-High-Energy-Radar) · [反馈问题](https://github.com/NieR4ever/DDM-High-Energy-Radar/issues) | [@Nier4ever](https://github.com/Nier4ever) | [v1.3.9](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/high-energy-radar-v1.3.9) |
| <img src="plugins/wall_spatial_audio/icon.png" width="24" alt=""> [画面墙空间音频](plugins/wall_spatial_audio/README.md) | [社区插件](https://github.com/NieR4ever/DDM-Spatial-Audio) · [反馈问题](https://github.com/NieR4ever/DDM-Spatial-Audio/issues) | [@Nier4ever](https://github.com/Nier4ever) | [v1.0.11](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/wall-spatial-audio-v1.0.11) |
| <img src="plugins/local_audio_replay/icon.png" width="24" alt=""> [声音预录](plugins/local_audio_replay/README.md) | [社区插件](https://github.com/NieR4ever/DDM-Audio-Replay) · [反馈问题](https://github.com/NieR4ever/DDM-Audio-Replay/issues) | [@Nier4ever](https://github.com/Nier4ever) | [v1.6.4](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/local-audio-replay-v1.6.4) |
| <img src="plugins/danmaku_history/icon.png" width="24" alt=""> [弹幕浮窗历史](plugins/danmaku_history/README.md) | [社区插件](https://github.com/NieR4ever/DDM-Danmaku-History) · [反馈问题](https://github.com/NieR4ever/DDM-Danmaku-History/issues) | [@Nier4ever](https://github.com/Nier4ever) | [v1.3.5](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/danmaku-history-v1.3.5) |
| <img src="plugins/vup_radar/icon.png" width="24" alt=""> [VUP 雷达 · 虚拟主播开播监控](plugins/vup_radar/README.md) | [社区插件](https://github.com/NieR4ever/DDM-VUP-Radar) · [反馈问题](https://github.com/NieR4ever/DDM-VUP-Radar/issues) | [@Nier4ever](https://github.com/Nier4ever) | [v1.5.8](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/vup-radar-v1.5.8) |
| <img src="plugins/ddtracker/icon.png" width="24" alt=""> [DD轨迹](plugins/ddtracker/README.md) | [社区插件](https://github.com/laplace-dragon/DDTracker-CE) · [反馈问题](https://github.com/laplace-dragon/DDTracker-CE/issues) | [@laplace-dragon](https://github.com/laplace-dragon) | [v1.0.2](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/ddtracker-v1.0.2) |
| <img src="plugins/match_sync/icon.png" width="24" alt=""> [比赛二路同步](plugins/match_sync/README.md) | 对齐比赛主画面与多路解说，混合声音及弹幕。使用其他平台前先启用对应平台插件。 | 维护 [@Lanpropro](https://github.com/Lanpropro) | [v2.2.2](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/match-sync-v2.2.2) |
| [录制与切片](plugins/DDCut_Replay/README.md) | 录制中回看与标记、多轨剪辑、本地字幕识别和视频导出。 | 维护 [@Lanpropro](https://github.com/Lanpropro) | [v0.1-preview.4](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/ddcut-replay-v0.1-preview.4) |
| <img src="plugins/f1_play/icon.png" width="24" alt=""> [F1 Play](plugins/f1_play/README.md) | 赛事工作区、直播对齐、画中画与遥测。 | 维护 [@Lanpropro](https://github.com/Lanpropro) | [v1.0](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/f1-play-v1.0)（Preview） |
| <img src="docs/assets/platforms/bilibili.png" alt="" width="20" height="20"> [B站直播互动](plugins/bili_live/README.md) | 使用本体登录，发送弹幕和表情，浏览礼物目录及背包。 | 作者 [@reon-nynes](https://github.com/reon-nynes)，兼容维护 [@Lanpropro](https://github.com/Lanpropro) | [本体内置](https://github.com/Lanpropro/DD_Monitor_CE/releases/tag/v0.9.1) |
| <img src="docs/assets/platforms/bilibili.png" alt="" width="20" height="20"> [B站稍后再看](plugins/bili_watchlater/README.md) | 浏览稍后再看，将视频放入画面墙。需要本体 **0.8 热修复 1** 或具备相同接口的更新版本。 | 作者 [@Mrhaimian](https://github.com/Mrhaimian)，兼容维护与界面制作 [@Lanpropro](https://github.com/Lanpropro) | [v1.5.4](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/bili-watchlater-v1.5.4) |
| [网络代理](plugins/proxy_control/README.md) | 导入订阅与节点，按需启动代理，查看连接、测速与切换配置。 | 维护 [@Lanpropro](https://github.com/Lanpropro) | [v1.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/proxy-control-v1.1) |
| <img src="plugins/live_translate/store-icon.png" alt="" width="20" height="20"> [实时翻译](plugins/live_translate/README.md) | 在直播格显示日语等多语原文和中文字幕，默认使用两套 1.7B 模型。 | [@Lanpropro](https://github.com/Lanpropro)，预览版贡献 [@Soraray](https://github.com/Soraray) | [v1.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/live-translate-v1.1) |
| <img src="plugins/m3u_live/icon.png" alt="" width="20" height="20"> [IPTV Play](plugins/m3u_live/README.md) | 电视预设、M3U 播放列表及 HLS 导入。需要配套宿主的通用频道接口。 | [@Lanpropro](https://github.com/Lanpropro) | [v1.2](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/m3u-live-v1.2) |

## 安装与更新

**插件商店安装**：在本体中打开「设置 → 插件 → 插件商店」，选择插件，按提示安装、启用并重启。插件安装与更新各自独立。

**手动导入**：从上表或 [GitHub Releases](https://github.com/Lanpropro/DD_Monitor_Plugins/releases) 下载对应版本的插件 ZIP，在「设置 → 插件」点击「装载插件…」或拖入 ZIP，启用后按提示重启。请选择 Release 附件里的单插件 ZIP，GitHub 自动生成的 Source code ZIP 是整个仓库的源码。

<details>
<summary>数据目录与旧版手动更新</summary>

手动复制时，将插件文件夹放入当前数据目录的 `plugins_user/<ID>/`。安装版默认使用当前用户的 AppData，便携版和源码版默认使用程序旁的目录，实际路径以本体「数据与存储」为准。手动更新同 ID 的插件前，先退出本体，再按对应 Release 的说明操作。

源码运行使用本体依赖，安装版与便携版使用本体随附的运行环境。平台请求沿用本体网络及代理配置。

</details>

## 反馈问题

- **社区插件的功能异常或建议** → 在[社区插件目录](community/README.md)找到插件，点击「反馈问题」直接联系作者。
- **下载、安装、更新或商店问题** → [向官方反馈](https://github.com/Lanpropro/DD_Monitor_Plugins/issues/new/choose)。目录里找不到插件或作者仓库无法访问时，也请用这个入口。

请附上插件和本体版本、复现步骤、预期与实际结果。分享日志或截图前，请遮住账号、Cookie 和密钥。

## 开发与贡献

**第一次开发插件**，可以先试试[官方社区插件开发示例「主播速览」](https://github.com/Lanpropro/DD_Monitor_Plugin_Template)。它用 5 位虚构主播演示头像列表、搜索和状态筛选，无需登录。按[首次运行指南](https://github.com/Lanpropro/DD_Monitor_Plugin_Template#第一次运行)完成打包和装载后，就能从功能中心打开示例。

**设计插件界面**时，先看[主播头像、图标与整页对照](https://github.com/Lanpropro/DD_Monitor_CE/blob/0f4651bb442b1723859f27204d1ff775c328a868/docs/features/interface-design.md#整页示例)，再从 [Qt 控件截图与动效图鉴](https://github.com/Lanpropro/DD_Monitor_CE/blob/0f4651bb442b1723859f27204d1ff775c328a868/docs/development/ui-gallery.md) 选择控件。需要接入宿主或提交 PR 时，参考[界面贡献指南](https://github.com/Lanpropro/DD_Monitor_CE/blob/0f4651bb442b1723859f27204d1ff775c328a868/docs/development/ui-contribution.md)。

**在自己的仓库维护插件**。用[插件模板](https://github.com/Lanpropro/DD_Monitor_Plugin_Template/generate)创建公开仓库，发布带插件 ZIP 的稳定版，再[申请收录](https://github.com/Lanpropro/DD_Monitor_Plugins/issues/new?template=4-community.yml)。作者在自己的 Issues 接收反馈。收录后发布新版无需重复申请，官方每天北京时间 12:00 和 00:00 检查更新，按[分级审核与发布规则](community/release-guide.md)处理新版本。

**直接贡献源码**。修改本仓库的 `plugins/<ID>/` 或延续已有投稿时，向 `develop` 提交 Pull Request。提交材料、测试和验收要求见[贡献指南](CONTRIBUTING.md)。

[插件开发指南](docs/development/README.md) · [投稿与更新](CONTRIBUTING.md#独立仓库投稿) · [增量记录](docs/changes/README.md) · [发布记录](docs/releases/README.md) · [文档中心](docs/README.md)

<details>
<summary>源码版本与本地打包</summary>

下表记录当前分支的源码版本。公开安装包版本见上方下载入口。

| 插件 | ID | 源码版本 |
| --- | --- | --- |
| 高能雷达 · 弹幕爆点 | `high_energy_radar` | 1.3.9 |
| 画面墙空间音频 | `wall_spatial_audio` | 1.0.11 |
| 声音预录 | `local_audio_replay` | 1.6.4 |
| 弹幕浮窗历史 | `danmaku_history` | 1.3.5 |
| VUP 雷达 · 虚拟主播开播监控 | `vup_radar` | 1.5.8 |
| DD轨迹 | `ddtracker` | 1.0.2 |
| 虎牙直播 | `huya_live` | 1.0.1 |
| 斗鱼直播 | `douyu_live` | 1.0.1 |
| 抖音直播 | `douyin_live` | 1.1.1 |
| Twitch直播 | `twitch_live` | 1.0.2 |
| YouTube直播 | `youtube_live` | 1.1.2 |
| CHZZK直播 | `chzzk_live` | 1.1 |
| 比赛二路同步 | `match_sync` | 2.2.2 |
| 录制与切片 | `ddcut_replay` | 0.1-preview.4 |
| F1 Play（Preview） | `f1_play` | 1.0 |
| B站直播互动 | `bili_live` | 1.1 |
| B站稍后再看 | `bili_watchlater` | 1.5.4 |
| 网络代理 | `proxy_control` | 1.1 |
| 实时翻译 | `live_translate` | 1.1 |
| IPTV Play | `m3u_live` | 1.2 |
| 企鹅体育 | `qie_live` | 1.1 |
| 腾讯视频直播 | `tencent_video_live` | 1.1 |
| 国内直播平台（组合包） | `domestic_live` | 2.0 |
| 海外直播平台（组合包） | `global_live` | 1.2 |

在干净的源码工作树中构建并校验。仅打包指定插件时传入 `--plugin <ID>`。

```powershell
python tools/build_plugins.py
python tests/check_packages.py --host ../DD_Monitor_CE
```

单插件 ZIP 输出到 `dist/`，包内随附许可与来源说明。标签、ZIP 与正式发布校验流程见[贡献指南](CONTRIBUTING.md#新版本发布门槛)。

</details>

## 致谢与许可

感谢所有为 DD监控室CE 插件贡献代码、修复问题和完善文档的朋友。

[![DD监控室CE 插件贡献者](https://contrib.rocks/image?repo=Lanpropro/DD_Monitor_Plugins)](https://github.com/Lanpropro/DD_Monitor_Plugins/graphs/contributors)

本仓库从 [DD监控室CE](https://github.com/Lanpropro/DD_Monitor_CE) 的 `4bf84bc` 基线提取并独立维护，采用 [GNU LGPL v2.1](LICENSE)。第三方来源与声明见 [NOTICE](NOTICE.md)。
