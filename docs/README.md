# 插件文档中心

> 类型：索引 ｜ 状态：维护中 ｜ 适用版本：全部版本 ｜ 更新：2026-11-15 ｜ 读者：插件作者、维护者、用户

本仓库的文档入口。插件源码在 `plugins/<ID>/`，每个插件独立版本；网站已迁出到
[DD_Monitor_Website](https://github.com/Lanpropro/DD_Monitor_Website)。

## 快速入口

| 我想… | 先看 |
| --- | --- |
| 社区投稿和作者反馈 | [独立仓库与更新审核](../community/README.md) |
| 第一次参与插件开发 | [贡献指南](../CONTRIBUTING.md) → [插件开发指南](development/README.md) |
| 了解某个插件 | 下方[插件文档](#插件文档) |
| 知道本版改了什么、还没发布什么 | [增量更新记录](changes/README.md) |
| 查已发布的说明 | [发布记录](releases/README.md) |
| 查目录和本机资料边界 | [仓库目录与资料分类](repository-layout.md) |
| 写文档或整理文档 | [插件文档规范](standards/documentation.md) |
| 了解网站如何同步 | [网站迁移与入口](../WEBSITE.md) |

## 文档地图

### 开发流程

| 文档 | 内容 |
| --- | --- |
| [贡献指南](../CONTRIBUTING.md) | 分支、PR、验证、打包与发布规则 |
| [插件开发指南](development/README.md) | 宿主契约、环境、测试、打包、发布与文档清单 |
| [插件文档规范](standards/documentation.md) | 本仓库的文档分层、元信息、记录与校验规则 |
| [真实使用监测记录](development/match-live-evidence.md) | 比赛二路现场数据的保留方式 |
| [平台独立包迁移](development/platform-packages.md) | 六个独立平台候选的依赖打包、组合包兼容及回滚 |
| [CHZZK 人工验收](../plugins/chzzk_live/ACCEPTANCE.md) | 公开直播、声音、画质、预览、游客弹幕与禁用重启步骤 |

### 变更与发布

| 文档 | 内容 |
| --- | --- |
| [增量更新记录](changes/README.md) | 每个插件上次公开发布后的条目、证据和发布注意 |
| [发布记录](releases/README.md) | 公开版本说明、已删除 Release 的快照与哈希来源 |
| [历史开发资料](archive/README.md) | 已完成的实施计划；不代表当前待办 |

### 插件文档

| 插件 | 源码版本 | 文档 |
| --- | --- | --- |
| 高能雷达 · 弹幕爆点 | 1.3.9 | [README](../plugins/high_energy_radar/README.md) |
| 画面墙空间音频 | 1.0.11 | [README](../plugins/wall_spatial_audio/README.md) |
| 声音预录 | 1.6.4 | [README](../plugins/local_audio_replay/README.md) |
| 弹幕浮窗历史 | 1.3.5 | [README](../plugins/danmaku_history/README.md) |
| VUP 雷达 · 虚拟主播开播监控 | 1.5.8 | [README](../plugins/vup_radar/README.md) |
| DD轨迹 | 1.0.2 | [README](../plugins/ddtracker/README.md) |
| 国内直播平台（虎牙 / 斗鱼 / 抖音） | 2.0 | [README](../plugins/domestic_live/README.md) |
| 海外直播平台（Twitch / YouTube） | 1.2 | [README](../plugins/global_live/README.md) |
| 比赛二路同步 | 2.2.2 | [README](../plugins/match_sync/README.md) |
| 录制与切片 | 0.1-preview.4 | [README](../plugins/DDCut_Replay/README.md) |
| F1 Play Preview | 1.0 | [README](../plugins/f1_play/README.md) |
| B站直播互动 | 1.1 | [README](../plugins/bili_live/README.md) |
| 网络代理 | 1.1 | [README](../plugins/proxy_control/README.md) |
| 实时翻译 | 1.1 | [README](../plugins/live_translate/README.md) |
| IPTV Play | 1.2 | [README](../plugins/m3u_live/README.md) |
| 企鹅体育 | 1.1 | [README](../plugins/qie_live/README.md) |
| 腾讯视频直播 | 1.1 | [README](../plugins/tencent_video_live/README.md) |
| B站稍后再看 | 1.5.3 | [README](../plugins/bili_watchlater/README.md) |
| 虎牙直播（独立平台） | 1.0.1 | [README](../plugins/huya_live/README.md) |
| 斗鱼直播（独立平台） | 1.0.1 | [README](../plugins/douyu_live/README.md) |
| 抖音直播（独立平台） | 1.1.1 | [README](../plugins/douyin_live/README.md) |
| Twitch直播（独立平台） | 1.0.2 | [README](../plugins/twitch_live/README.md) |
| YouTube直播（独立平台） | 1.1.2 | [README](../plugins/youtube_live/README.md) |
| CHZZK直播（独立平台） | 1.1 | [README](../plugins/chzzk_live/README.md) |

源码版本取自各插件 `plugin.json` 的当前分支值，不代表已发布的安装包。线上公开版本以[发布记录](releases/README.md)和 GitHub Releases 为准。

### 资源与边界

| 文档 | 内容 |
| --- | --- |
| [仓库目录与资料分类](repository-layout.md) | 持续维护的文件、本机资料、分支与工作树 |
| [平台图标说明](assets/platforms/README.md) | README 卡片图标的来源与许可 |
| [网站迁移与入口](../WEBSITE.md) | 网站仓库、站点构建与发布入口 |

## 维护约定

- 长期文档在标题下写元信息：类型、状态、适用版本、更新日期、读者；发布说明和历史归档除外。
- 每完成一项插件改动并通过对应验收，更新 `docs/changes/<插件ID>.md`，随代码同一个 PR 提交；发布时再汇总到
  `docs/releases/`。
- `docs/releases/` 受 `sources.json` 哈希约束；发布后原则上保留原文，经维护者明确授权的同版本修订按[文档规范](standards/documentation.md)保留旧正文和来源。新结论写进新的说明或增量记录。
- 新增或移动文档时同步更新本页索引和相对链接；跨仓库引用使用完整 GitHub URL。
- 提交前运行：

```powershell
python tests/check_contributing.py
python -m compileall -q plugins tests tools
git diff --check
```

完整流程见[插件开发指南](development/README.md)，共享的写作原则见本体仓库的
[开发文档规范](https://github.com/Lanpropro/DD_Monitor_CE/blob/develop/docs/standards/documentation.md)。
