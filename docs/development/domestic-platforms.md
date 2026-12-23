# 国内直播平台职责与回归

独立包由 `platform_single.py` 注册。`interaction_control.py` 管理各平台的控件、请求和发送锁，`interaction_input.py` 负责输入法及详情对话框。`interaction_composer.py` 每格持有一份草稿、请求引用与 250 ms 身份定时器，换房先取消，关闭时停止计时。三个控件平级继承 TextComposer。

仅斗鱼的 `douyu_input.py` 使用 `douyu_gifts.py` 和 `douyu_gift_models.py`。虎牙使用 `huya_composer.py`，抖音使用 `douyin_composer.py`，后者持有表情和官网桥接。旧组合和第三方仍可从 `douyu_composer.py` 导入相应类。

修改映射后重新构建国内三包和旧组合，运行 `tests/check_domestic_install.py --host <宿主目录>`，在临时目录检查安装、迁移、重启、升级回滚和按需加载。共享交互另跑 `check_domestic_modules.py` 与 `check_douyu_interaction.py`。所有专项使用隔离数据。
