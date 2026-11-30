# 比赛二路同步增量记录

插件 ID：`match_sync`。

当前公开版本：[2.0（包版本 2.0.3）](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/match-sync-v2.0.3)。

记录规则与条目模板见[增量记录入口](README.md)。

## 待发布

[PR #65](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/65) 已按维护者要求关闭，未合并；实现分支保留，完整独立框选接线未纳入当前开发基线，也不记为已验收。

## 已发布 2.0（2026-11-27）

安装包版本为 2.0.3，最低本体版本为 0.9.1。包含三人好友同看、独立滚动的成员与同步详情、一键比赛声校准、最长 30 分钟回看和新用户默认 D3D11。已验证公开版 2.0.2 升级保留配置，并对照发布标签核验了公开 ZIP。

详见[发布说明](../releases/RELEASE-match-sync-v2.0.3.md)、[公开附件](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/match-sync-v2.0.3)及[develop PR](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/109)和[main PR](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/110)。

## 已发布 2.0 Pre-release 2（2026-11-26）

本次打包当前已联调的 Qt Quick 滚动弹幕、D3D11 原生呈现、画中画和控件响应优化。Windows x64 随包提供原生呈现程序。主画面设置提示 D3D11 可减少播放卡顿，并记忆手动选择。使用旧本体的 Qt Quick 能力时同样保留透明叠加和光栅回退。原生合成与交互回归使用隔离素材，实播性能记录来自前置候选。详见[预览版说明](../releases/RELEASE-match-sync-v2.0.2.md)。

## 已发布 v1.7.0（2026-11-13）

- 在公开 v1.6.1 的基础上发布计时器辅助人工对齐、控件样式调整、主路缓冲安全余量、断流计时器复核、历史取帧延后、全屏控制栏自动隐藏、悬停反馈、插件独立弹幕观看设置及职责拆分。范围以[正式说明](../releases/RELEASE-match-sync-v1.7.0.md)为准。
- 标签内记录了功能专项、打包与隔离安装检查，以及计时器功能的用户验收。真实直播流畅度、低配置播放和 OCR 识别仍需人工复验；发布不表示这些体验问题已经解决。
- v1.6.1 的功能中心入口热修复已先行正式发布；本版从该公开版本继续迭代。

2026-11-16 已将计时器辅助对齐、控制台滚动、独立弹幕设置、对照与全屏调整等通过 [PR #68～#73](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/73) 纳入 `develop`；这次集成未更改 v1.7.0 的正式附件。自动检查和人工验收边界详见[开发与增量历史](../archive/match-sync-development-through-20261116.md)。

发布前的实验、回退、局部人工验收及旧版本状态完整保存在[开发与增量历史](../archive/match-sync-development-through-20261116.md)。

## 2026-11-30 计时器辅助对齐窗口

控件在创建时归属最终父窗口，减少完整子树重复继承样式。通过计时器采样、OCR、取消、手动审核与偏移应用回归。在根开发版以玩机器为主路、CSBOY 加入对齐、CS-advent 独立播放，顺序打开 CSBOY 的计时器窗口各五次，首帧中位数从 234.7 ms 降至 156.0 ms。前后为不同进程和直播时段。功能分支待审核，尚未发布。

同日三路实播中，辅助控件刷新曾因房间偏移表已清空而抛出 `KeyError`。辅助定时器现在会核对快照与现有房间，下一张完整快照到达即恢复刷新。回归覆盖偏移失效、添加房间、移除房间及之后的正常刷新。根开发版已试用三路切主画面、独立播放、重新对齐及移除后撤销。
