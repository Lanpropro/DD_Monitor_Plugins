# 虎牙直播增量记录

插件ID：`huya_live`。当前公开基线为 [v1.0.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/huya-live-v1.0.1)。

协议实现来源于[组合插件公开基线](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/domestic-live-v2.0)及后续开发源码；独立包的发布记录见下文。

## 待发布

暂无新增条目。

## 已发布 v1.0.1（2026-12-26）

- [开发线 #279](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/279) 与 [发布线 #280](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/280) 均已合入。[源码标签](https://github.com/Lanpropro/DD_Monitor_Plugins/tree/huya-live-v1.0.1) 指向 `3795111f308f721172a376c1297e432ecd8c86a3`。[受检发布](https://github.com/Lanpropro/DD_Monitor_Plugins/actions/runs/51918141434) 已通过。
- [GitHub 正式包](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/huya-live-v1.0.1/huya_live-1.0.1.zip) 共 51795 字节，SHA-256 `48bc772a1816a00e3a8a0bd363a07580e2221b74c75cdb8caa41e23ee1758359`。从 v1.0 升级后核对 26 个文件、平台注册、测试数据和回滚副本。
- [官网详情](https://ddmonitor.top/plugins/huya_live)、[GitHub Pages](https://lanpropro.github.io/DD_Monitor_Website/plugins/huya_live) 和正式本体 1.1.5 空缓存商店均已回下载并核对。[城通镜像](https://ddmonitor.top/dl/huya_live-1.0.1.zip) 已回读校验，旧版镜像及其 GitHub 备用附件保留。

维护者已确认本版人工验收通过。开发集成见 [#268](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/268)，发布范围见 [v1.0.1 说明](../releases/RELEASE-huya-live-v1.0.1.md)。

### 重构前宿主适配（2026-12-23）

沿用当前宿主画质菜单的短标签，在完整描述校验 4K 权益，在菜单校验档位。Logo 回归同时检查关注页预览区、旧通用网格和扩展区路径。未更改业务行为。

### 国内共享交互拆分（已集成）

三平台共用每格输入、身份检查与请求生命周期，分别装入本平台控件。礼物仅随斗鱼打包，保留旧导入。交互 158 项通过。见[职责与回归](../development/domestic-platforms.md)。

### 虎牙与斗鱼账号、播放拆分（已集成）

账号关注与播放按平台独立打包，保留平台实例的画质、线路缓存与锁。高画质授权、播放恢复、关注、交互及模块专项通过。

## 已发布 v1.0（2026-11-19）

- 与 [本体 0.8 热修复 1](https://github.com/Lanpropro/DD_Monitor_CE/releases/tag/v0.8) 配套发布。 [历史说明](../releases/RELEASE-huya-live-v1.0.md) · [旧版备用附件](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/huya-live-v1.0/huya_live-1.0.zip)
- 标签源码 a7c9316134a0e85f36bcbcdf2d05d0ced4b48cc0 已进入 `develop` 与 `main`。正式包 52146 字节，SHA-256 `bcd65fd725efb48d5692cc678b6f678b6725b5d235753eb2a6ff441525e99c65`。

## 开发历史

### 2026-11-19｜1.0正式发布准备（历史记录）

维护者要求随0.8热修复1发布，六个独立平台插件的版本统一为1.0，稍后再看保持1.0。保留最新develop中的海外播放、账号、音频同步和平台拆分修复；旧组合包版本及附件不覆盖。源码先经PR进入develop/main，再从标签Git对象构建并由受检工作流公开。尚未公开发布，最终包大小和SHA256在发布后核对记录。

### 按平台独立打包（2026-11-15，待人工验收）

- 只注册`huya`平台；按显式清单内置共享代码，运行时不依赖其他插件。原平台取流／账号行为沿用，房间ID、关注与账号存储键不变。
- 首次安装继承声明的组合包设置和启用状态，关闭后重启保持关闭；对应旧组合平台停止重复注册，保留目录与设置用于回滚。
- 独立安装、共存迁移、源码一致性与Qt控件专项通过，配套宿主迁移替身10项通过。参见[PR67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)及[设计与回滚](../development/platform-packages.md)。实际账号和声音听感待人工验收，候选未合并、未发布。

## 2026-11-16：原有平台功能人工确认

- 验收：维护者在插件管理对话确认「原先平台的功能都是正常的」，允许先确认原有平台范围；本条只记录这一实际反馈，不补写未经逐项确认的场景或性能结论。
- 来源：安装的六个独立包共72个运行文件与PR #67原提交0233ff5一致；本平台的安装核对详见管理对话。
- 边界：后续抖音、斗鱼修复继续按具体提交和问题单独核对，不能视为已被本次验收覆盖；CHZZK不在本次通过范围。
- 集成状态：[PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)保持草稿，待新增平台验收及当前develop冲突处理后再完整集成；本条不改变清单版本或发布附件。
