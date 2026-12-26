# YouTube直播增量记录

插件ID：`youtube_live`。当前公开基线为 [v1.1.1](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/youtube-live-v1.1.1)。

协议实现来源于[组合插件公开基线](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/tag/global-live-v1.2)及后续开发源码；独立包的发布记录见下文。

## 待发布

暂无新增条目。

## 已发布 v1.1.1（2026-12-26）

- [开发线 #279](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/279) 与 [发布线 #280](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/280) 均已合入。[源码标签](https://github.com/Lanpropro/DD_Monitor_Plugins/tree/youtube-live-v1.1.1) 指向 `3795111f308f721172a376c1297e432ecd8c86a3`。[受检发布](https://github.com/Lanpropro/DD_Monitor_Plugins/actions/runs/51918287058) 已通过。
- [GitHub 正式包](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/youtube-live-v1.1.1/youtube_live-1.1.1.zip) 共 12165772 字节，SHA-256 `2d502c4d7add8e9de2036a8043caa4cd2721a30d991740993005d3fb9613f6ca`。从 v1.1 升级后核对 23 个文件、平台注册、测试数据和回滚副本。
- [官网详情](https://ddmonitor.top/plugins/youtube_live)、[GitHub Pages](https://lanpropro.github.io/DD_Monitor_Website/plugins/youtube_live) 和正式本体 1.1.5 空缓存商店均已回下载并核对。[城通镜像](https://ddmonitor.top/dl/youtube_live-1.1.1.zip) 已回读校验，旧版镜像及其 GitHub 备用附件保留。

维护者已确认本版人工验收通过。开发集成见 [#277](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/277)，发布范围见 [v1.1.1 说明](../releases/RELEASE-youtube-live-v1.1.1.md)。

### 2026-12-26｜海外平台职责重构

- [PR #277](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/277) 已合入 develop（`d3a0a5a`）。候选 `80e8e5f` 与合入文件树一致，三包安装和 9 项跨包回归通过。
- 独立包验收增加 15 种安装顺序、组合包逐步迁移、禁用重启、卸载和升级回滚。临时目录实装回归 check_global_install.py 通过，未改安装协议。
- 公共 HTTP 与 HLS 画质逻辑独立，平台继续管理会话与缓存。模块、网页登录、授权错误、高清播放和 CHZZK 离线检查共 57 项通过。
- YouTube 频道、直播资料与 Google OAuth 订阅分离，保留已验收的 554865c 网页登录解析与登录地址。模块、协议、网页登录和账号错误共 32 项通过，重构后真实登录与订阅仍待复核。
- 独立包把自适应格式排序及 HLS 回退画质编号映射移入 youtube_quality.py，元数据、锁和会话仍由播放实例管理。26 项离线检查通过，含 4K/2K 目录、重复回退、无声轨、过期回调和预览隔离，未升级运行时。

### 2026-12-26｜YouTube 网页登录

- 本机登录验收通过。插件 `554865c` 配合宿主日常版 `30462aaa`，在默认 Edge 的独立窗口登录并手动关窗后，软件成功识别账号。保留该流程，暂缓自动返回。该次登录复测未覆盖订阅导入。
- 网页登录直接进入 YouTube 登录页。确认账号时仅解析登录配置，跳过非 JSON 脚本，导入关注时再读取订阅列表。无法解析时区分登录配置与订阅页面错误。

## 已发布 v1.1（2026-11-25）

### 2026-11-25｜恢复 YouTube 直播的 2K／4K 画质选项

旧版 yt-dlp 遇到更新后的 YouTube 播放器脚本时解析失败，二路回退到这场直播最高仅有 1080p60 的 HLS 列表。将解析器固定到上游稳定版 2026.11.23，使用独立缓存目录和对应的 SHA256 校验。[上游问题记录](https://github.com/yt-dlp/yt-dlp/issues/18123)

使用反馈中的公开直播，在隔离的比赛二路界面从低画质分别切到 2K 与 4K，确认实际解码为 2560×1440 与 3840×2160，均为 VP9、60 FPS，并收到音频。通过 YouTube 取流回归、独立平台包检查及宿主媒体源检查。多路同时 4K 的流畅度尚未验收。

- 正式标签源码 `7454ef811f0483d4e86843f5f2afb440391e5636`。ZIP 大小 12163157 字节，SHA-256 `577f2c663f17933f17ecbdc1cbf35cdd04488c0f2ca3eee560fc6eeeb442ae06`。 [历史说明](../releases/RELEASE-youtube-live-v1.1.md) · [旧版备用附件](https://github.com/Lanpropro/DD_Monitor_Plugins/releases/download/youtube-live-v1.1/youtube_live-1.1.zip)
- 使用公开 v1.0 附件验证 0.8 热修复宿主重启升级、插件数据保留和商店识别。GitHub 受检发布工作流已通过。

## 已发布 v1.0（2026-11-19）

- 与 [本体 0.8 热修复 1](https://github.com/Lanpropro/DD_Monitor_CE/releases/tag/v0.8) 配套发布，现由 1.1 替代。[归档发布说明](../releases/RELEASE-youtube-live-v1.0.md)与[源码标签](https://github.com/Lanpropro/DD_Monitor_Plugins/tree/youtube-live-v1.0)继续保留。
- 正式安装包 12163116 字节，SHA-256 `cd81a1b67aabb44286dcd8e13e45cb4114c3da674cfd20210c15c0d9037e115d`。

## 开发历史

### 2026-11-19｜1.0正式发布准备（历史记录）

维护者要求随0.8热修复1发布，六个独立平台插件的版本统一为1.0，稍后再看保持1.0。保留最新develop中的海外播放、账号、音频同步和平台拆分修复；旧组合包版本及附件不覆盖。源码先经PR进入develop/main，再从标签Git对象构建并由受检工作流公开。尚未公开发布，最终包大小和SHA256在发布后核对记录。

### 1440p 播放与重连复验通过（2026-11-19）

- 软件内「直播流信息」现场显示 2560×1440、60 FPS 视频源、VP9 硬件解码及 AAC 立体声音轨。维护者确认持续播放、音画同步、重连加载提示和刷新后保留 1440p 档位均通过。
- 本次验收对应[插件 PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)、[宿主 PR #251](https://github.com/Lanpropro/DD_Monitor_CE/pull/251)及[本体 Issue #235](https://github.com/Lanpropro/DD_Monitor_CE/issues/235)。当前准备 0.1 首发，待兼容的 0.8 本体正式公开后发布。

### 重连反馈验收中的档位丢失与过期地址修正（2026-11-17，待复验）

- 维护者实际反馈：内置代理启动后最初无法播放，稍后回退HLS可播但没有2K；点击重连后1440p延迟出现，随后自动刷新又消失。现场60秒采样中HLS音视频时间持续推进、无冻结；同一内置端口实测约14秒可新鲜解析出308/1440p60，说明不能把失败统一归为代理未启动。
- 修复：悬停预览和HLS回退通过独立的旧协议实例取流，不覆盖主播放的画质目录；回退1080p时按已知档位标识返回实际画质，避免把HLS最高10000误当成1440p。只有主播放成功的新鲜格式目录才更新能力列表，换房间仍按房间隔离。
- 401/403/410会通知所有者淘汰对应版本的短期地址缓存，下一次重新解析；已发现的画质列表保留，迟到旧读取器不删除新地址。主播放、HLS/自适应预览、真实回退档位与过期缓存专项23/23通过；不据替身回归宣称外部403已消除。
- 配套宿主PR251复用重连按钮的旋转/高亮，并在取流期间显示“获取画质…”，完成、失败、取消与停止清理；旧请求完成不清掉新请求反馈。继续追加插件PR67和Issue235，候选未发布、待根入口人工复验。

### 独立插件补齐1440p60连续播放（2026-11-17，待界面人工验收）

- 对应[本体Issue #235](https://github.com/Lanpropro/DD_Monitor_CE/issues/235)。高画质实现仅加入`youtube_live`；`global_live`、Twitch、CHZZK的协议与行为不变。宿主只增加通用的私有媒体读取器交付接口。
- 按实际直播格式生成画质档位，支持VP9高画质+AAC音频；连续读取同一直播序号的分片，由宿主FFmpeg只复用为Matroska，不转码。1080p及以下优先H.264；自动从最低档开始，预览优先沿用HLS；切档、取消、停止和卸载回收独立读取器。
- 固定yt-dlp 2026.10.26、Node24.11.0与bgutil2.0.2来源校验组件。前两项首次自动下载并校验SHA256；bgutil及其锁定依赖随独立插件内置，许可证和源码保留。无需用户手动部署服务、导入Cookie或提供Token；第三方解析输出和媒体签名不进入错误提示。
- 实际证据：用户指定的`dklfSqHUu4c`在现有代理下返回308视频和140音频；连续约50秒读取/复用，ffprobe确认2560×1440、60fps、VP9、AAC，10秒双轨解码检查无报错。网络也出现过TLS关闭/超时和来源校验失败，不能将一次成功视为所有节点均稳定。
- 自动检查：画质选择、真实generator协议、缺音轨、非法来源、序号与部分读取、过期地址、停止、组件完整性及独立插件边界通过；宿主本机HTTP交付、消费者隔离、取消/卸载和播放器交接检查通过。声音听感、界面手选/自动来回切档和长时间播放待维护者从根`run.cmd`验收。
- 集成：追加原[PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)，依赖配套宿主接口；开发候选未发布，不关闭Issue235。下方“尚未实现”保留为此前调查时点，不能用于描述本候选的新状态。
- 起播进一步以音视频共同可用的直播头序号为准，避免音轨发布稍慢时请求未来分片；未来404按片长有限等待。新增两项回归后专项16/16通过。已安装候选的端到端重试仍出现分片读取失败、另一次在元数据阶段连接失败，不能据50秒独立媒体验证宣称当前节点的全链路稳定；界面人工验收继续待办。
- 为保留原有公开直播能力，首次打开及自动模式在高画质来源不可用时尝试原HLS路径；已展示的手选档位仍明确报错，不静默冒充2K。专项17/17通过。首次自动准备的下载/校验、来源解析与分片请求仍取决于当前网络。
- 安装路径验证：复用同场此前成功提取的真实格式元数据，实际通过插件回环交付进入libmpv；手选取得2560×1440 VP9、自动起步取得256×144 H.264，两次均连续超过8秒并识别到44.1kHz双声道音频。这一验证不包含当次重新提取元数据，不能掩盖此前连接失败。退出时发现的后台清理异常已改为直接关闭自有进程/管道，不再在解释器退出阶段新建线程池；新增回归后18/18通过。
- 后续真实请求记录显示头位置探测已返回有效头，但仍下载约1.5MB无须使用的旧分片并发生读取超时。探测改为取得有效响应头立即返回，避免为位置查询消费媒体正文；200/404探测均有不读正文回归。该修正针对已记录路径，不宣称消除外部TLS失败。

### 1440p60 直播实况核验（2026-11-17，尚未实现）

- 来源：[本体 Issue #235](https://github.com/Lanpropro/DD_Monitor_CE/issues/235)，以及维护者提供的公开直播 `dklfSqHUu4c`。维护者官网统计截图确认2560×1440@60、VP9（itag 308）与AAC（itag 140）；匿名公开页面也返回对应两路自适应格式，当前取得的响应没有HLS/DASH清单。
- 当前缺口：插件只接受H.264 HLS；Streamlink 8.6.1的YouTube直播路径不返回这些自适应格式。只移除编码筛选无法补齐分离音视频、直播分片与请求授权。
- 实际探测：公开页面中的308和140媒体地址直接请求均返回HTTP403。核验固定版本yt-dlp 2026.10.26后，普通提取遇到登录/客户端验证提示，Android VR客户端明确缺少GVS PO Token，Safari/iOS测试未成功取得格式，公开嵌入客户端对这场视频返回不可用（152-18）。网络超时/TLS失败与403并存，尚未确认403的唯一根因；这些结果不证明所有YouTube频道都需要登录。
- 结果：尚无可验收的2K连续播放修复，本轮没有改播放协议、清单版本或代理设置。后续仍需实现并真实验证高画质来源校验、连续分片、VP9视频与AAC音频同步、切档/停止清理；不能以菜单出现1440p或合成测试代替实播通过。
- 状态：原[PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)中保留此待实现边界；本条仅记录调查，不将Issue标为完成或发布新版本。技术依据：[Streamlink YouTube源码](https://github.com/streamlink/streamlink/blob/8.6.1/src/streamlink/plugins/youtube.py)、[yt-dlp PO Token说明](https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide)。

### 按平台独立打包（2026-11-15，待人工验收）

- 只注册`youtube`平台；按显式清单内置共享代码，运行时不依赖其他插件。原平台取流／账号行为沿用，房间ID、关注与账号存储键不变。
- 首次安装继承声明的组合包设置和启用状态，关闭后重启保持关闭；对应旧组合平台停止重复注册，保留目录与设置用于回滚。
- 独立安装、共存迁移、源码一致性与Qt控件专项通过，配套宿主迁移替身10项通过。参见[PR67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)及[设计与回滚](../development/platform-packages.md)。实际账号和声音听感待人工验收，候选未合并、未发布。

## 2026-11-16：原有平台功能人工确认

- 验收：维护者在插件管理对话确认「原先平台的功能都是正常的」，允许先确认原有平台范围；本条只记录这一实际反馈，不补写未经逐项确认的场景或性能结论。
- 来源：安装的六个独立包共72个运行文件与PR #67原提交0233ff5一致；本平台的安装核对详见管理对话。
- 边界：后续抖音、斗鱼修复继续按具体提交和问题单独核对，不能视为已被本次验收覆盖；CHZZK不在本次通过范围。
- 集成状态：[PR #67](https://github.com/Lanpropro/DD_Monitor_Plugins/pull/67)保持草稿，待新增平台验收及当前develop冲突处理后再完整集成；本条不改变清单版本或发布附件。
