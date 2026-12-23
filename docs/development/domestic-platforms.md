# 国内直播平台职责与回归

独立包由 `platform_single.py` 注册。`interaction_control.py` 管理各平台的控件、请求和发送锁，`interaction_input.py` 负责输入法及详情对话框。`interaction_composer.py` 每格持有一份草稿、请求引用与 250 ms 身份定时器，换房先取消，关闭时停止计时。三个控件平级继承 TextComposer。

仅斗鱼的 `douyu_input.py` 使用 `douyu_gifts.py` 和 `douyu_gift_models.py`。虎牙使用 `huya_composer.py`，抖音使用 `douyin_composer.py`，后者持有表情和官网桥接。旧组合和第三方仍可从 `douyu_composer.py` 导入相应类。

修改映射后重新构建国内三包和旧组合，运行 `tests/check_domestic_install.py --host <宿主目录>`，在临时目录检查安装、迁移、重启、升级回滚和按需加载。共享交互另跑 `check_domestic_modules.py` 与 `check_douyu_interaction.py`。所有专项使用隔离数据。

## 抖音

`douyin_platform.py` 持有 UID、主页、头像和回执缓存。账号与未开播关注映射在 `douyin_accounts.py`，房间查询与页面解析在 `douyin_rooms.py`，分享媒体与流选择在 `douyin_playback.py`。模块函数绑定到原平台实例，保留原调用入口。

`douyin_browser.py` 中 BrowserChat 管理预加载、空闲页面和关闭。每次发送由一个 _SendSession 管理文档代次、输入、回执和复核。轮询及复核定时器归对话框，后台广播观察归 BrowserChat。重载及回收页面时，旧文档回调失效。运行账号、查询与 Qt 浏览器专项，另需人工确认官网验证交互。

## 虎牙和斗鱼

各自的 `*_accounts.py` 负责账号与关注。`huya_playback.py` 负责播放凭据、组流、选路与 FLV/HLS 探测，虎牙适配器保留权益授权与画质策略。`douyu_playback.py` 负责播放凭据、拉流请求、实际 CDN 映射与失败恢复。两个适配器继续持有各自的画质、失败记录和锁，按原顺序建立解析器。

专项覆盖虎牙高画质与授权、斗鱼关注、播放授权、线路恢复及交互。真实权益和线路切换需现场复核。
