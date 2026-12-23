# DD轨迹 CE 版权与来源声明

Copyright (C) 2026 laplace-dragon

SPDX-License-Identifier: LGPL-2.1-only

本插件中由作者享有相应权利的代码和素材，包括从 DD轨迹独立版移植到本插件的部分，按 GNU 宽通用公共许可证第 2.1 版（GNU LGPL v2.1）授权。你可以依照随附的 [LICENSE](LICENSE) 复制、修改和再分发本插件。本插件不提供任何担保，包括对适销性或特定用途适用性的默示担保，具体以许可证及适用法律为准。

本声明仅适用于本插件，不改变 DD轨迹独立版整体的授权条件。第三方代码和素材的权利归各自权利人所有，适用各自的许可条款。

## 本地修订说明

2026-12-19，DD监控室CE 维护侧在 src/faces.py、src/popover.py、src/panel.py、src/controls.py、src/bridge.py、src/library.py、src/preview.py、src/report.py 中接入宿主背景和头像，增加浮动面板、进房排行与筛选。测试及说明同步更新，沿用原署名与许可。

2026-12-19，DD监控室CE 维护侧更新 src/panel.py 和 src/controls.py 的界面与设置，调整 src/bridge.py、src/worker.py、src/library.py、src/report.py 和 src/preview.py 的报告预览与导出，并更新测试及文档。原作者、上游仓库与 LGPL-2.1-only 许可保留。

2026-12-18，DD监控室CE 维护侧基于 https://github.com/laplace-dragon/DDTracker-CE 的 43c31c8 修订 src/events.py 的上舰配对和去重、src/bridge.py 的进程启动与无窗口加载，并更新本地版本与说明。修订沿用 LGPL-2.1-only，原作者与上游仓库保持不变。

2026-12-18，维护侧在 1.0.1.2 改用本机互动接口，移除联网采集，更新界面、记录范围、报告和回归测试。沿用原作者署名与 LGPL-2.1-only。

2026-12-18，维护侧在 1.0.1.3 调整功能栏入口和北京时间日报、周报，保留原有许可证和署名。

## 移植来源

插件使用 DD轨迹 v1.2.3 的部分采集协议、计算、报告实现和应用图标。图标取自原有 app-icon.ico 的 128 × 128 PNG 图层。原项目为 https://github.com/laplace-dragon/DDTracker 。

INTERACT_WORD_V2 消息的字段对应关系参考 https://github.com/bd-dxg/bili-danmu/blob/main/Agents.md 。使用原 DD轨迹的 protobuf 字段读取器实现。

## 运行环境

宿主为 https://github.com/Lanpropro/DD_Monitor_CE 。插件通过宿主提供的 Python 和 PySide6 运行，不在本包中另行分发这些依赖或宿主程序。

2026-12-19，DD监控室CE 维护侧在 src/controls.py、src/panel.py、src/library.py 更新统计卡、图标、时间和主播筛选，补充测试与说明。

2026-12-19，DD监控室CE 维护侧在 src/popover.py、src/panel.py 分离浮动面板与整页的背景处理，更新回归与说明。

2026-12-19，DD监控室CE 维护侧新增 src/material.py 并调整 src/panel.py、src/popover.py、回归和文档，使用监控室原生配色及静态壁纸模糊组件。仅参考 PCL Living Fork 的视觉分层，未引入其代码或素材。

2026-12-19，DD监控室CE 维护侧更新 src/popover.py、src/controls.py、src/panel.py 和 src/library.py 的点击处理、操作图标、配色及按周期统计，补充回归和说明。

2026-12-19，DD监控室CE 维护侧新增 src/date_range.py，更新 src/panel.py、src/material.py、日期筛选回归和说明。

2026-12-19，DD监控室CE 维护侧更新 src/controls.py、src/date_range.py、src/panel.py、src/bridge.py、src/popover.py 及 src/preview.py，支持年月跳转、分档配色与面板内报告，补充回归与说明。

2026-12-19，DD监控室CE 维护侧新增 src/watch.py，更新 src/bridge.py、src/worker.py、src/library.py、src/report.py、src/preview.py 和 src/panel.py，增加本机观看计时、报告和分页调整，补充回归与说明。

2026-12-19，DD监控室CE 维护侧更新 src/panel.py，移除互动记录双击弹窗，保留悬停提示，修正补录控件和直播间说明，补充测试与说明。

2026-12-19，DD监控室CE 维护侧更新 src/library.py、src/panel.py、src/preview.py 和 src/report.py，调整其他互动分类名称与报告付费分页，补充测试与说明。

2026-12-22 至 23 日，DD监控室CE 维护侧在 src/bridge.py 和 src/worker.py 中增加工作进程恢复后的回执补写与去重，更新 plugin.json 的最低本体版本至 1.1.5，同步补充测试和说明。
