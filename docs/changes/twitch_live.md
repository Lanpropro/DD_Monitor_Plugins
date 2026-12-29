# Twitch直播增量记录

插件ID：`twitch_live`。当前公开基线为 [v1.0.2](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/twitch-live-v1.0.2)。

协议实现来源于[组合插件公开基线](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/global-live-v1.2)及后续开发源码；独立包的发布记录见下文。

## 待发布

## 已发布 v1.0.2（2026-12-29）

- [发布说明](../releases/RELEASE-twitch-live-v1.0.2.md) · [开发线 #324](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/324) · [发布线 #325](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/325) · [受检发布](https://github.com/Lanpropro/DD_Monitor_Plugins/actions/runs/52551746223)。[源码标签](https://github.com/Lanpropro/DD_Monitor_Plugins/tree/twitch-live-v1.0.2) 指向 `b94665d1d66529adcd8c610ab9e7079456c2fdd9`。
- [官网下载](https://ddmonitor.top/plugins/twitch_live) · [GitHub 正式包](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/twitch-live-v1.0.2/twitch_live-1.0.2.zip)。`twitch_live-1.0.2.zip` 共 27175 字节，SHA-256 `7626f4ae4a282dd4c5e4ab286915d18b7d254235a9aa79a11310235a0e4603ce`。
- GitHub 正式附件与源码标签的 16 项逐一相符。正式本体 1.1.7 空缓存商店验签和下载通过。从 1.0.1 和 1.0.2-preview.3 升级均保留测试数据和旧版备份。
- 保留证书链和主机名校验，调整 Windows 下的 Twitch 公开频道查询、刷新和 Streamlink 取流。反馈者原网络下的结果仍待确认。1.0.1 的最终说明及附件信息已归档，保留源码标签。

### 2026-12-29｜1.0.2 正式候选

- 沿用 `6b02771d` 的预览版代码，更新正式版号与说明。预览包在本体 1.1.5、1.1.7 后台添加 xQc、Ninja 和 CritterVision，刷新 xQc 成功。CritterVision 在自动画质和 1080p 下分别连续播放 15 秒，确认播放时间推进和解码画面变化。未验收反馈者原网络。
- 查询、刷新和 Streamlink 取流保留 TLS 验证。单独发布 Twitch 插件，不修改本体、其他平台的请求行为或账号流程。

### 2026-12-29｜Windows 证书兼容（1.0.2-preview.3，本地测试）

- 反馈者在 1.1.5 上查询 xQc 遇到 `unable to get local issuer certificate`。参考其对 1.0.1 的建议，在当前分支的频道查询、刷新和 Streamlink 取流中加载 Windows 系统信任。直连和代理均保留证书与主机名校验，不改系统证书、自定义 CA 或其他平台会话。
- 保留频道查询的短码及有限重试。仅调整公开网络请求，不修改账号或本体播放器。使用 `tests/check_global_protocols.py` 覆盖实际请求入口、代理、其他平台和自定义证书配置。回环测试验证受信任的测试证书可用，未受信任或主机名错误时仍拒绝。
- 追踪 `function/twitch-windows-tls`，基于 `6eac40d5`。待反馈者在原网络分别复测频道添加和实际播放。

### 2026-12-29｜频道添加复测（1.0.2-preview.2，本地测试）

- 在开发基线 `1de0446b` 上沿用 `4b46876c` 的频道查询修复和诊断码。更新转测说明，明确已关注和未开播时的验证方法。
- 在 `tests/check_global_protocols.py` 增加离线回归，检查频道链接在未开播且标题、头像同时读取失败时仍能识别频道。模拟数据只用于检查行为，反馈者首次失败原因待确认。
- 追踪 `function/twitch-retest-1229` 本次提交。该轮仅供本体 1.1.7 转测。

### 2026-12-27｜频道添加失败诊断（1.0.2-preview.1，本地测试）

- 确认频道名和直播状态有效后，允许标题、头像或预览图单独读取失败。关键字段异常时保留原有状态，避免误判下播。
- 频道请求只在超时、连接异常和 HTTP 502、503、504 时重试一次，拒绝和限流直接提示。添加失败时在提示开头显示短码，区分网络、代理、接口和频道问题。代理标记仅表示请求时选用的配置。
- `tests/check_global_protocols.py` 覆盖添加失败提示、脱敏、代理分流、有限重试和频道数据校验。该轮待反馈者复测。

## 已发布 v1.0.1（2026-12-26）

- [开发线 #279](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/279) 与 [发布线 #280](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/280) 均已合入。[源码标签](https://github.com/Lanpropro/DD_Monitor_Plugins/tree/twitch-live-v1.0.1) 指向 `3795111f308f721172a376c1297e432ecd8c86a3`。[受检发布](https://github.com/Lanpropro/DD_Monitor_Plugins/actions/runs/51918152221) 已通过。
- 历史附件 `https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/twitch-live-v1.0.1/twitch_live-1.0.1.zip` 共 24534 字节，SHA-256 `2024b4115f2aa2925b6497909d4d1a7d80e7ac0b39fa146fa5c4c90410bcc0d3`。从 v1.0 升级后核对 16 个文件、平台注册、测试数据和回滚副本。
- [官网详情](https://ddmonitor.top/plugins/twitch_live)、[GitHub Pages](https://lanpropro.github.io/DD_Monitor_Website/plugins/twitch_live) 和正式本体 1.1.5 空缓存商店均已回下载并核对。当时核验的镜像地址为 `https://ddmonitor.top/dl/twitch_live-1.0.1.zip`。当前版本请从[官网详情](https://ddmonitor.top/plugins/twitch_live)下载。

维护者已确认本版人工验收通过。开发集成见 [#277](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/277)，发布范围见 [v1.0.1 说明](../releases/RELEASE-twitch-live-v1.0.1.md)。

### 2026-12-26｜海外平台职责重构

- [PR #277](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/277) 已合入 develop（`d3a0a5a`）。候选 `80e8e5f` 与合入文件树一致，三包安装和 9 项跨包回归通过。
- 独立包验收增加 15 种安装顺序、组合包逐步迁移、禁用重启、卸载和升级回滚。临时目录实装回归 check_global_install.py 通过，未改安装协议。
- 公共 HTTP 与 HLS 画质逻辑独立，平台继续管理会话与缓存。模块、网页登录、授权错误、高清播放和 CHZZK 离线检查共 57 项通过。
- Twitch 频道链接与公开状态、Helix 授权账号与关注分页分离。保持网页登录入口、客户端校验和授权范围。频道、身份、权限与分页专项及网页登录回归通过。

## 已发布 v1.0（2026-11-19）

- 与 [本体 0.8 热修复 1](https://github.com/Lanpropro/DD_Monitor_CE/releases/tag/v0.8) 配套发布。 [历史说明](../releases/RELEASE-twitch-live-v1.0.md) · [旧版备用附件](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/twitch-live-v1.0/twitch_live-1.0.zip)
- 标签源码 a7c9316134a0e85f36bcbcdf2d05d0ced4b48cc0 已进入 `develop` 与 `main`。正式包 22637 字节，SHA-256 `269fcf1ee5b109c417f0b1dbb42b1f7c79c30971f6ded1baf62ac96e0dae5f66`。

## 开发历史

### 2026-11-19｜1.0正式发布准备（历史记录）

维护者要求随0.8热修复1发布，六个独立平台插件的版本统一为1.0，稍后再看保持1.0。保留最新develop中的海外播放、账号、音频同步和平台拆分修复；旧组合包版本及附件不覆盖。源码先经PR进入develop/main，再从标签Git对象构建并由受检工作流公开。尚未公开发布，最终包大小和SHA256在发布后核对记录。

### 按平台独立打包（2026-11-15，待人工验收）

- 只注册`twitch`平台；按显式清单内置共享代码，运行时不依赖其他插件。原平台取流／账号行为沿用，房间ID、关注与账号存储键不变。
- 首次安装继承声明的组合包设置和启用状态，关闭后重启保持关闭；对应旧组合平台停止重复注册，保留目录与设置用于回滚。
- 独立安装、共存迁移、源码一致性与Qt控件专项通过，配套宿主迁移替身10项通过。参见[PR67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)及[设计与回滚](../development/platform-packages.md)。实际账号和声音听感待人工验收，候选未合并、未发布。

## 2026-11-16：原有平台功能人工确认

- 验收：维护者在插件管理对话确认「原先平台的功能都是正常的」，允许先确认原有平台范围；本条只记录这一实际反馈，不补写未经逐项确认的场景或性能结论。
- 来源：安装的六个独立包共72个运行文件与PR #67原提交0233ff5一致；本平台的安装核对详见管理对话。
- 边界：后续抖音、斗鱼修复继续按具体提交和问题单独核对，不能视为已被本次验收覆盖；CHZZK不在本次通过范围。
- 集成状态：[PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)保持草稿，待新增平台验收及当前develop冲突处理后再完整集成；本条不改变清单版本或发布附件。
