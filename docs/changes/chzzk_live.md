# CHZZK直播增量记录

插件ID：`chzzk_live`。当前公开基线为 [v1.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/chzzk-live-v1.1)。

协议实现来源于[组合插件公开基线](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/global-live-v1.2)及后续开发源码；独立包的发布记录见下文。

## 待发布

暂无新增条目。

## 已发布 v1.1（2026-12-26）

- [开发线 #279](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/279) 与 [发布线 #280](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/280) 均已合入。[源码标签](https://github.com/Lanpropro/DD_Monitor_Plugins/tree/chzzk-live-v1.1) 指向 `3795111f308f721172a376c1297e432ecd8c86a3`。[受检发布](https://github.com/Lanpropro/DD_Monitor_Plugins/actions/runs/51918292689) 已通过。
- [GitHub 正式包](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/chzzk-live-v1.1/chzzk_live-1.1.zip) 共 25561 字节，SHA-256 `3e7c87168f83f6bc0f81dd30c8e21b48e452db0d812a30dd3ff212a765c64697`。从 v1.0 升级后核对 15 个文件、平台注册、测试数据和回滚副本。
- [官网详情](https://ddmonitor.top/plugins/chzzk_live)、[GitHub Pages](https://lanpropro.github.io/DD_Monitor_Website/plugins/chzzk_live) 和正式本体 1.1.5 空缓存商店均已回下载并核对。[城通镜像](https://ddmonitor.top/dl/chzzk_live-1.1.zip) 已回读校验，旧版镜像及其 GitHub 备用附件保留。

维护者已确认本版人工验收通过。开发集成见 [#277](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/277)、[#278](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/278)，发布范围见 [v1.1 说明](../releases/RELEASE-chzzk-live-v1.1.md)。

### 2026-12-26｜接入 CHZZK 游客弹幕

- 在 #277 之后从本机既有候选 `467581c` 保留访客接收协议及心跳、重连、消息过滤测试，分支 `function/global-chzzk-1226`。独立包和旧组合包按房间提供普通实时消息，不提供登录、发言或回看。
- 3 项离线聊天测试、9 项 CHZZK 专项和 6 项模块检查通过。新增未开播、未开放、受年龄限制时不建立聊天连接的断言。原候选于 2026-11-29 有公开频道接收记录，维护者已确认本次人工验收通过。

### 2026-12-26｜海外平台职责重构

- [PR #277](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/277) 已合入 develop（`d3a0a5a`）。候选 `80e8e5f` 与合入文件树一致，三包安装和 9 项跨包回归通过。
- 独立包验收增加 15 种安装顺序、组合包逐步迁移、禁用重启、卸载和升级回滚。临时目录实装回归 check_global_install.py 通过，未改安装协议。
- 公共 HTTP 与 HLS 画质逻辑独立，平台继续管理会话与缓存。模块、网页登录、授权错误、高清播放和 CHZZK 离线检查共 57 项通过。
- CHZZK 的 Streamlink 直播流适配独立，原模块兼容导出 LiveChzzk。9 项专项与 6 项模块检查通过，覆盖公开直播、受限直播、仅低延迟流及不取回看。该重构提交不包含账号或聊天功能。

## 已发布 v1.0（2026-11-19）

- 与 [本体 0.8 热修复 1](https://github.com/Lanpropro/DD_Monitor_CE/releases/tag/v0.8) 配套发布。 [历史说明](../releases/RELEASE-chzzk-live-v1.0.md) · [旧版备用附件](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/chzzk-live-v1.0/chzzk_live-1.0.zip)
- 标签源码 a7c9316134a0e85f36bcbcdf2d05d0ced4b48cc0 已进入 `develop` 与 `main`。正式包 22594 字节，SHA-256 `75fa71ef15613b6ce5e7abb019a38dfacd3a50878521e3be954a1ae3dd4aa943`。

## 开发历史

### 2026-11-19｜1.0正式发布准备（历史记录）

维护者要求随0.8热修复1发布，六个独立平台插件的版本统一为1.0，稍后再看保持1.0。保留最新develop中的海外播放、账号、音频同步和平台拆分修复；旧组合包版本及附件不覆盖。源码先经PR进入develop/main，再从标签Git对象构建并由受检工作流公开。尚未公开发布，最终包大小和SHA256在发布后核对记录。

### 2026-11-19｜公开直播人工验收

- 维护者确认 CHZZK 正常播放。此次反馈记录播放通过，未单独报告实际最高解码分辨率、持续时间或各操作结果。
- 验收对应[平台拆分 PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)。0.1 首发候选要求 DD Monitor CE 0.8，兼容本体正式公开后发布。

### 2026-11-16｜冲突整合与人工验收准备

- 同步 develop 的平台列表、文档中心及包检查；共享依赖也进入标签来源的发布校验。CHZZK 运行实现与此前候选及本机已安装的6个运行／清单文件一致，不引入 #76。
- 自动包检查、六包独立安装／迁移5项、CHZZK离线8项、贡献文档14项及发布门槛10项通过；新增[人工验收清单](../../plugins/chzzk_live/ACCEPTANCE.md)，覆盖真实声音、最高画质持续播放、预览隔离、停止重播、本地关注、未开播与禁用重启。
- 追踪：[PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)。本次仅完成冲突整合及自动回归，CHZZK仍未人工验收、未合并、未发布；历史144p静音样本不视为1080p或声音通过。

### 按平台独立打包（2026-11-15，待人工验收）

- 只注册`chzzk`平台；按显式清单内置共享代码，运行时不依赖其他插件。原平台取流／账号行为沿用，房间ID、关注与账号存储键不变。
- 首次安装继承声明的组合包设置和启用状态，关闭后重启保持关闭；对应旧组合平台停止重复注册，保留目录与设置用于回滚。
- 独立安装、共存迁移、源码一致性与Qt控件专项通过，配套宿主迁移替身10项通过。参见[PR67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)及[设计与回滚](../development/platform-packages.md)。实际账号和声音听感待人工验收，候选未合并、未发布。

## 2026-11-16：人工验收边界确认

- 维护者明确说明CHZZK尚未人工验收，保持待验收开发候选。原有平台功能正常的确认不适用于本新增平台，不据此合并整个PR或发布该平台。
- 追踪：[PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)。现有自动回归和历史低画质样本不替代用户的真实播放、声音及稳定性验收。
