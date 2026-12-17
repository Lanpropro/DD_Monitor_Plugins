# DD轨迹 CE 版权与来源声明

Copyright (C) 2026 laplace-dragon

SPDX-License-Identifier: LGPL-2.1-only

本插件中由作者享有相应权利的代码和素材，包括从 DD轨迹独立版移植到本插件的部分，按 GNU 宽通用公共许可证第 2.1 版（GNU LGPL v2.1）授权。你可以依照随附的 [LICENSE](LICENSE) 复制、修改和再分发本插件。本插件不提供任何担保，包括对适销性或特定用途适用性的默示担保，具体以许可证及适用法律为准。

本声明仅适用于本插件，不改变 DD轨迹独立版整体的授权条件。第三方代码和素材的权利归各自权利人所有，适用各自的许可条款。

## 移植来源

插件使用 DD轨迹 v1.2.3 的部分采集协议、计算、报告实现和应用图标。图标取自原有 app-icon.ico 的 128 × 128 PNG 图层。原项目为 https://github.com/laplace-dragon/DDTracker 。

INTERACT_WORD_V2 消息的字段对应关系参考 https://github.com/bd-dxg/bili-danmu/blob/main/Agents.md 。使用原 DD轨迹的 protobuf 字段读取器实现。

## 运行环境

宿主为 https://github.com/Lanpropro/DD_Monitor_CE 。插件通过宿主提供的 Python、PySide6、aiohttp、certifi 和 Brotli 运行，不在本包中另行分发这些依赖或宿主程序。
