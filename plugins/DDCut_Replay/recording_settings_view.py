"""DDCut settings layout for capture routing, native recording and HLS options."""
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ddm.ui import StepperControl

from .settings_groups import SettingsGroups, settings_row


def directory_field(edit, browse):
    widget = QWidget()
    row = QHBoxLayout(widget)
    row.setContentsMargins(0, 0, 0, 0)
    edit.setMaximumWidth(205)
    edit.setMinimumWidth(85)
    widget.setFocusProxy(edit)
    row.addWidget(edit)
    row.addWidget(browse)
    return widget


def build_recording_view(options, controls):
    page = SettingsGroups('本体录制')
    sections = []
    for _ in range(2):
        section = QWidget()
        body = QVBoxLayout(section)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(page.body.spacing())
        page.body.addWidget(section)
        sections.append(section)
    native, clips_page = sections
    _, routing = page.group('录制方式', '选择格子录制按钮使用的方式。', body=native.layout())
    # The full page keeps the explanatory mode text below the selector.
    for index, title in enumerate(('仅本体', '仅切片', '同时录制')):
        options.mode.setItemText(index, title)
    options.add_takeover_row(routing)
    settings_row(routing, '格子录制方式', '录制或缓存运行时不能切换方式。', options.mode)

    if controls is not None:
        add_native_groups(page, options, controls, native.layout())

    _, clips = page.group('', '仅切片与同时录制使用这些参数。', body=clips_page.layout())
    settings_row(clips, '切片保存目录', '留空时沿用本体录像保存位置。', directory_field(options.directory, options.browse_button))
    settings_row(clips, 'HLS 目标分段时长', '分段在关键帧封口，实际时长可能超过设定值。', StepperControl(options.segment))
    settings_row(clips, '采集弹幕', '保存用于录像回看和亮点分析的弹幕。', options.danmaku)
    settings_row(clips, '直播控制栏标记', '切片录制期间显示图钉。录制保存后，可在素材预览时间轴查看标记。', options.live_markers)
    page.body.addStretch(1)
    return page, sections


def add_native_groups(page, options, controls, body):
    _, capture = page.group('本体录制开关与磁盘', '设置格子录制和录制时的磁盘保护。', body=body)
    settings_row(capture, '启用格子录制', '在直播格子中提供开始和停止录制。', controls['recording_enabled'])
    settings_row(capture, '锁定可用最高画质', '在本体录像开始时锁定当前直播可用的最高画质。', controls['lock_quality'])
    settings_row(capture, '磁盘空间警戒线', '剩余空间低于设定值时停止录制。', controls['min_free_stepper'], 'MB')

    _, original = page.group('本体录像', '仅本体与同时录制使用这些参数。', body=body)
    settings_row(original, '保存目录', '本体录像和即时回放的保存位置。',
                 directory_field(controls['directory'], controls['browse']))
    for key, title, hint, unit in (
            ('format', '输出格式', '选择保存录像的文件格式。', ''),
            ('codec', '编码方式', '原始流直存或 H.264 重编码。', ''),
            ('encoder', '编码器', 'H.264 重编码时使用。', ''),
            ('bitrate_stepper', '视频码率', '适用于 H.264 重编码。', 'kbps'),
            ('fps', '帧率', '适用于 H.264 重编码。', 'fps'),
            ('segment_stepper', '自动分段', '达到设定时长后保存当前文件并开始下一段。', '分钟')):
        settings_row(original, title, hint, controls[key], unit)

    _, replay = page.group('本体即时回放', '设置本体直播格子的即时回放缓存。', body=body)
    for key, title, hint, unit in (
            ('replay_enabled', '启用即时回放', '启用直播格子的即时回放缓存。', ''),
            ('replay_scope', '缓存范围', '按需开启，或自动缓存播放中的格子。', ''),
            ('replay_max_stepper', '缓存格子上限', '在所有播放格子模式下生效。', ''),
            ('replay_minutes_stepper', '保留最近', '设置即时回放保留的时间。', '分钟')):
        settings_row(replay, title, hint, controls[key], unit)
    options.native_cards = [rows.parentWidget() for rows in (capture, original, replay)]
