# 抖音直播增量记录

插件ID：`douyin_live`。当前公开基线为 [v1.1.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/douyin-live-v1.1.1)。

协议实现来源于[组合插件公开基线](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/domestic-live-v2.0)及后续开发源码；独立包的发布记录见下文。

## 待发布

暂无新增条目。

## 已发布 v1.1.1（2026-12-26）

- [开发线 #279](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/279) 与 [发布线 #280](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/280) 均已合入。[源码标签](https://github.com/Lanpropro/DD_Monitor_Plugins/tree/douyin-live-v1.1.1) 指向 `3795111f308f721172a376c1297e432ecd8c86a3`。[受检发布](https://github.com/Lanpropro/DD_Monitor_Plugins/actions/runs/51918136837) 已通过。
- [GitHub 正式包](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/douyin-live-v1.1.1/douyin_live-1.1.1.zip) 共 85637 字节，SHA-256 `534344b1881808253a61380f4d87b33e0a0258fd5efb1449cc3f4581181f7117`。从 v1.1 升级后核对 34 个文件、平台注册、测试数据和回滚副本。
- [官网详情](https://ddmonitor.top/plugins/douyin_live)、[GitHub Pages](https://lanpropro.github.io/DD_Monitor_Website/plugins/douyin_live) 和正式本体 1.1.5 空缓存商店均已回下载并核对。[城通镜像](https://ddmonitor.top/dl/douyin_live-1.1.1.zip) 已回读校验，旧版镜像及其 GitHub 备用附件保留。

维护者已确认本版人工验收通过。开发集成见 [#268](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/268)，发布范围见 [v1.1.1 说明](../releases/RELEASE-douyin-live-v1.1.1.md)。

### 国内共享交互拆分（已集成）

三平台共用每格输入、身份检查与请求生命周期，分别装入本平台控件。礼物仅随斗鱼打包，保留旧导入。交互 158 项通过。见[职责与回归](../development/domestic-platforms.md)。

### 抖音账号、房间、媒体与官网会话（已集成）

拆分平台职责和单次发送会话。保留预加载、手动复核和后台回执，旧文档回调不得修改新一轮轮询。账号、查询、分享链接、模块和 Qt 浏览器专项通过。

## 已发布 v1.1（2026-12-13）

- [develop #219](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/219) · [main #220](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/220) · [发布校验](https://github.com/Lanpropro/DD_Monitor_Plugins/actions/runs/49008540895) · [官网部署](https://github.com/Lanpropro/DD_Monitor_Website/actions/runs/49008599117)
- [旧版备用附件](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/douyin-live-v1.1/douyin_live-1.1.zip) 共 83901 字节，SHA-256 `8ebb12068c1b30092a6fa00978ec83c97bdfbccff87dbda3efe4a7b8c70ffbeb`。GitHub、官网国内平台分组和详情页、正式本体 1.1.2 标签源码的空缓存商店均已实际下载核对。商店验收中仅版本元数据使用 GitHub 认证，附件从公开地址下载。
- 互动 158 项、隔离网页 79 项、查房 62 项、模块 5 项和关注检查通过。使用本体 0.8、1.1.2 标签源码与日常开发版验证从 1.0 正式包升级，保留原有文件。

- 修复独立包发送组件加载失败。主动点击输入框或编辑时预加载，空白输入框离焦或空闲超时释放。官网明确受理后恢复输入，以单个消息 ID 核对广播，第二层 ID 仅用于诊断。登录、验证、HTTP 403 或未确认时保留草稿，不自动重发。
- 新增公开表情选择、连续插入与混排，使用宿主的播放弹窗底色。已验证开发版能加载 214 项，深浅主题在不同底色不透明度下均保持图标清晰。
- 复用已验证的主播与房间映射。首次确认主页但尚无房间号时，使用账号引用先关注，后续刷新自动关联。真实离线主页及模拟开播切换已验收，未观察到真实开播切换。
- 维护者在开发版确认重新登录后发言成功。官网受理与其他观众可见性分开处理。即时本地回显需要配套本体，正式本体 1.1.2 以接收广播为准。真实混排表情的发送效果仍待现场验证。
- 定版源码 `3f93e0ac9b1c02aefe558a3c26124225a230671c`，来自开发候选 `583129c`。仅发布抖音独立包，见[发布说明](../releases/RELEASE-douyin-live-v1.1.md)。

## 已发布 v1.0（2026-11-19）

- 与 [本体 0.8 热修复 1](https://github.com/Lanpropro/DD_Monitor_CE/releases/tag/v0.8) 配套发布。 [归档说明](../releases/RELEASE-douyin-live-v1.0.md) · [源码标签](https://github.com/Lanpropro/DD_Monitor_Plugins/tree/douyin-live-v1.0)
- 标签源码 a7c9316134a0e85f36bcbcdf2d05d0ced4b48cc0 已进入 `develop` 与 `main`。正式包 66960 字节，SHA-256 `572facc667e25df8420afeb92374b68ce3a8dd8a9955a30c15782f07aa0683bd`。

### 2026-11-19｜1.0正式发布准备（历史记录）

维护者要求随0.8热修复1发布，六个独立平台插件的版本统一为1.0，稍后再看保持1.0。保留最新develop中的海外播放、账号、音频同步和平台拆分修复；旧组合包版本及附件不覆盖。源码先经PR进入develop/main，再从标签Git对象构建并由受检工作流公开。尚未公开发布，最终包大小和SHA256在发布后核对记录。

### 按平台独立打包（2026-11-15，待人工验收）

- 只注册`douyin`平台；按显式清单内置共享代码，运行时不依赖其他插件。原平台取流／账号行为沿用，房间ID、关注与账号存储键不变。
- 首次安装继承声明的组合包设置和启用状态，关闭后重启保持关闭；对应旧组合平台停止重复注册，保留目录与设置用于回滚。
- 独立安装、共存迁移、源码一致性与Qt控件专项通过，配套宿主迁移替身10项通过。参见[PR67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)及[设计与回滚](../development/platform-packages.md)。实际账号和声音听感待人工验收，候选未合并、未发布。

## 2026-11-16：原有平台功能人工确认

- 验收：维护者在插件管理对话确认「原先平台的功能都是正常的」，允许先确认原有平台范围；本条只记录这一实际反馈，不补写未经逐项确认的场景或性能结论。
- 来源：安装的六个独立包共72个运行文件与PR #67原提交0233ff5一致；本平台的安装核对详见管理对话。
- 边界：后续抖音、斗鱼修复继续按具体提交和问题单独核对，不能视为已被本次验收覆盖；CHZZK不在本次通过范围。
- 集成状态：[PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)保持草稿，待新增平台验收及当前develop冲突处理后再完整集成；本条不改变清单版本或发布附件。
