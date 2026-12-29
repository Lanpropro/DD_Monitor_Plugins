# 海外平台模块边界

> 类型：设计 ｜ 状态：维护中 ｜ 适用版本：海外平台开发候选 ｜ 更新：2026-12-26 ｜ 读者：开发者

## 公共模块

- `plugin.py` 保留组合包注册与旧类、工具导出。`platform_single.py` 只负责独立包注册和卸载。独立包通过 `tools/platform_bundles.json` 嵌入所需源码，运行时无需安装组合包。
- `public_http.py` 管理公开请求重试、官方链接和图片域名检查。`public_hls.py` 负责 H.264 过滤、分辨率及帧率排序、画质编号与选档，不保存播放地址。
- `public_live.py` 持有每实例画质表，协调状态轮询、取流与弹幕入口，兼容导出旧 HTTP 方法。一次取流使用一个 Streamlink 会话，请求在原线程完成并在 finally 中关闭。超时、重试、预览选档和账号验证顺序不变。
- `account_common.py` 只提供无状态账号辅助函数，`web_accounts.py` 保留旧网页登录导出。宿主负责浏览器、OAuth 授权窗口与账号加密。Logo 控制器由宿主窗口持有，插件卸载时移除事件过滤器。

见[平台独立包迁移](platform-packages.md)及[国内模块边界](domestic-modules.md)。本次不调整协议参数，也不以结构拆分推断性能改善。

离线验证入口：`python tests/check_global_modules.py --host <宿主目录>`，以及`check_global_web_accounts.py`、`check_chzzk.py`、`check_youtube_account_errors.py`。根宿主`selfcheck_global_live`按实际协议所有者设置替身，避免依赖旧聚合入口的内部导入。

## Twitch

`twitch_platform.py` 保留平台接口、频道 URL 和网页登录入口。`twitch_rooms.py` 解析频道与公开状态，`twitch_oauth.py` 验证客户端、读取授权账号与 Helix 关注分页，`twitch_accounts.py` 继续负责网页登录协议。分页游标和已见频道只存在于单次请求中。离线检查见 `check_global_protocols.py` 与 `check_global_web_accounts.py`。

## YouTube

单房间账号播放仅在支持 `PluginContext.request_youtube_playback` 的本体可选。宿主核对插件归属并在 GUI 线程确认，授权对象以当前网页身份和登录周期判断有效性。独立包的 `youtube_playback.py` 按房间保管本次授权，预览固定匿名，画质缓存匹配代理、目标地址和授权。旧请求不能撤销新授权。`youtube_adaptive.py` 在读取分片和交付数据时检查撤销。

`youtube_tools.py` 再校验两项本机可执行文件，账号模式只接受单个官方 HTTPS 地址，不启用外部提供器。固定版本从标准输入读取配置并把 Cookie 限定到输入域名。上游已将此请求头兼容入口标记为弃用，升级时须以虚构数据复核域名隔离，失效时禁用此入口。不得把凭据放入命令行或导出到文件。测试入口为 `check_youtube_adaptive.py` 与本体 `selfcheck_browser_accounts.py`。

`youtube_platform.py` 分派网页登录和 OAuth，保留旧组合包的直播校验入口 `LiveYouTube`。`youtube_rooms.py` 解析直播地址和公开资料，频道没有常规直播时再检查视频页的当前首映。`YouTubePlatform` 实例保留频道到首映的临时跳转，状态查询始终从频道原始入口开始。`youtube_playback.py` 根据当前地址区分短时缓存，供独立包的播放和预览使用。缺少播放器资料时只认主视频区域明确的直播状态，并核对当前视频和频道，网络异常保留给本体分类。`youtube_accounts.py` 解析网页登录配置，只有导入时才解析订阅列表。`youtube_oauth.py` 读取 Google 身份和授权订阅，由 `youtube_account_errors.py` 分类错误。登录仍进入 `/signin` 并由用户关闭独立窗口。

网页导入时，`youtube_accounts.py` 识别当前标签、列表标识、按钮命令与旧式翻页标记。续页按来源筛选追加或刷新内容，分页异常仅显示固定原因、页数和去重频道数。每次导入独立记录频道和已用标记，遇到冲突、无效或循环标记时停止，避免提交部分列表。未识别的响应不能当作空列表或翻页结束。离线回归见 `check_global_web_accounts.py`。

独立包的 `youtube_playback.py` 负责播放决策与回退、每实例元数据锁及媒体源的创建和失效。`youtube_quality.py` 只计算自适应格式和 HLS 回退的实际画质编号。预览不写主画质表，已声明的手动高清档位不得静默降级。元数据保留原有 60 秒有效期与代理匹配条件，旧读流器不能清除更新后的目录。`youtube_adaptive.py` 继续处理分段读取及复用，外部工具与运行时版本保持不变。组合包和另外两个独立包不包含高清运行时。

## CHZZK

`chzzk.py` 负责频道链接、状态、房间资料和只读弹幕客户端入口。第三方 Streamlink 接口适配位于 `chzzk_playback.py`，仅选择公开直播 HLS，不调用回看接口；`chzzk.LiveChzzk` 继续指向同一解析器类。未开播、受限、接口错误各自保留原语义。不提供账号登录或发送功能。

`chzzk_danmaku.py` 以访客身份接收公开直播间的普通实时消息，沿用宿主 `LiveDanmakuClient` 生命周期。每次重连重新查询聊天室，未开播、未开放、需要年龄验证时不连接聊天室。客户端由宿主按房间创建、停止；不缓存访客令牌。运行 `check_chzzk_chat.py` 使用本地 HTTP 和 WebSocket 替身，不连接真实服务。

## 独立安装与升级

构建三个独立包和旧组合包后，执行 `python tests/check_global_install.py --host <宿主目录>`。临时目录中按 15 种顺序安装独立包，验证旧版设置继承、部分替换、禁用重启、卸载后注册与 Logo 清理。每次重启使用新管理器，清除测试进程已导入的插件模块，避免复用上轮安装。单包升级检查备份、用户文件及其他包保持原样，并模拟替换失败验证回滚。历史公开包的升级另由 `check_platform_packages.py --previous-youtube-archive` 检查。
