# YouTube直播独立插件 v1.1.2

插件ID：`youtube_live`，版本1.1.2。只注册`youtube`，可以独立启用、更新与回滚。最低支持 DD Monitor CE 0.8。请先升级本体，再安装插件。

1.1.2 修复部分订阅列表翻页失败和直播链接无法识别的问题。确认网页账号后，本次导入直接使用已取得的频道页。短暂断线、请求超时或部分服务端错误时，整次读取最多自动重试两次。需要本人验证或请求受限时，请按提示操作。频道当前有首映时可识别为开播，预约和回放不会触发开播。使用本体 1.1.5 时，首映与直播统一显示「直播中」。建议使用本体 1.1.7，以区分「首映中」与「直播中」，并在导入页自动查询可见频道的状态。

账号、链接和基础HLS协议复用`plugins/global_live/`对应职责模块；高画质取流、连续分片、音视频复用和运行时准备只在本独立插件目录维护。构建工具按`tools/platform_bundles.json`内置账号及公共组件，安装后不需要组合包或其他平台插件。不要直接复制本目录作为安装包。

旧组合包仍保留兼容。新插件首次启动继承旧启用状态和声明的设置，房间ID、账号身份、关注、分组及画质不改名；安装新插件后，对应平台由它接管，禁用后不会由组合包重新启用。

详情与验证见[平台独立包迁移](../../docs/development/platform-packages.md)。构建：`python tools/build_plugins.py`，验证：`python tests/check_platform_packages.py --host <宿主目录>`。安装包：`youtube_live-1.1.2.zip`。

支持公开直播的VP9高画质分片与AAC音频，经FFmpeg只复用、不转码交给宿主播放器。档位取自真实格式，含源提供的1440p60；自动从最低档起步，手选保留实际分辨率。1080p及以下优先H.264；悬停预览优先沿用低码率HLS。

匿名播放首次打开或自动模式下高画质来源不可用时，会尝试原有HLS路径；已经展示的手选高画质失败会明确报错。如请求超时，请先确认当前网络或代理可以正常访问 YouTube。

需要包含`retain_media_source`接口的宿主（建议使用 0.8 热修复 1 或更新版本）。旧宿主继续使用原 HLS。首次高画质播放自动准备固定版本 yt-dlp 2026.11.23 和 Node 24.11.0（Windows x64），通过现有代理下载官方文件并核对 SHA256。无需手动安装依赖。

### 自动选择播放身份

在支持此功能的本体（如 1.1.7）上，打开直播、切换画质或重连时自动检查当前网页登录。已登录则由本机 yt-dlp 使用该会话取流，未登录、登录过期或只有 OAuth 订阅授权时匿名取流。无需逐格确认，旧宿主和悬停预览仍匿名。播放继续使用本体 MPV。

使用账号可能触发[平台验证或限制](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#youtube)。收到验证或拒绝后，该房间暂停使用这次登录，重连不会解除限制。请先在官网确认账号状态，重新网页登录后再试。退出或换号后旧会话停止用于读取，刷新订阅不会中断同一账号的播放。

软件仅使用本应用的 YouTube 网页会话，不读取系统浏览器资料。登录数据只在内存中传给已校验的 yt-dlp，不写入命令行、日志、临时 Cookie 文件或 MPV。MCP 查询仅提供取流模式和进度分类，不返回账号、房间号或媒体地址。

私有来源校验组件为bgutil 2.0.2，随包保存源码、锁文件与许可证；只启用脚本提供器，不连接本机未知HTTP服务。缓存位于`%LOCALAPPDATA%/DDMonitorCE/YouTubeMedia`。重建组件：检出`26475e9d3665b972c4aeb83b4dbaafcf64b88438`，从server/package.json移除可选canvas原生依赖并更新锁文件，`npm ci --ignore-scripts`、`node node_modules/typescript/bin/tsc`，再运行`python tools/build_youtube_provider.py --provider <源码目录>`。实际变更说明在组件内`SOURCE.json`，未用canvas原生扩展；下载地址、SHA256在`youtube_runtime.py`中固定。

Issue #235实播验证及限制见[增量记录](../../docs/changes/youtube_live.md)。
