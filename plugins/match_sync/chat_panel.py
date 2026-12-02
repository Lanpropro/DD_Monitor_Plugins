"""Chat panel. Existing component ownership and lifecycle are preserved."""
from __future__ import annotations

from collections import deque
from html import escape
import time

from ddm.images import load_room_avatar
from ddm.widgets import DanmakuPanel, circular_pixmap

from .panels import ChatConnectionIcon
from PySide6.QtGui import QCursor, QFont, QImage, QPainter, QPen, QTextCursor
from PySide6.QtCore import QEvent, QPointF, QPropertyAnimation, QTimer, Qt
from ddm import config, motion, theme


class SendingDanmakuPanel(DanmakuPanel):
    PLAYBACK_BATCH = 16
    PLAYBACK_BACKLOG = 64
    SOURCE_DISPLAY_SETTING = 'chat_source_display'

    def __init__(self, viewer):
        super().__init__(viewer)
        previous = self.count
        self.count = ChatConnectionIcon(self.header)
        self.count.setObjectName('DanmakuCount')
        self.header.layout().replaceWidget(previous, self.count)
        previous.hide()
        previous.deleteLater()
        self._refresh_count()
        self.viewer = viewer
        context = getattr(viewer, 'context', None)
        self.source_display = ('avatar' if context is not None
                               and context.setting(self.SOURCE_DISPLAY_SETTING) == 'avatar' else 'name')
        self._source_avatars = {}
        self._legacy_entry_fields = None
        self._replay_section = False
        self._playback_events = deque()
        self._playback_flush = QTimer(self)
        self._playback_flush.setSingleShot(True)
        self._playback_flush.timeout.connect(self._flush_playback_batch)
        self._scroll_animation = QPropertyAnimation(self.body.verticalScrollBar(), b'value', self)
        self._scroll_animation.setDuration(220)
        self._scroll_animation.setEasingCurve(motion.THEME_WAVE_EASING)
        self.body.userScrolled.connect(self._scroll_animation.stop)
        self.bottom_button.setAutoDefault(False)
        self.bottom_button.setDefault(False)
        self.bottom_button.setFocusPolicy(Qt.NoFocus)
        self._divider_resize = QTimer(self)
        self._divider_resize.setSingleShot(True)
        self._divider_resize.timeout.connect(self._resize_dividers)
        self.body.viewport().installEventFilter(self)
        self._host_style = None
        self._host_style_timer = QTimer(self)
        self._host_style_timer.timeout.connect(self._sync_host_style)
        self._sync_host_style()

    def showEvent(self, event):
        self._sync_host_style()
        if self._host_style is not None:
            self._host_style_timer.start(500)
        super().showEvent(event)

    def hideEvent(self, event):
        self._host_style_timer.stop()
        super().hideEvent(event)

    def _sync_host_style(self):
        context = getattr(self.viewer, 'context', None)
        if context is None:
            return
        # Supported hosts do not publish settings changes. Read the live values only while visible.
        settings = getattr(context.window, 'settings', {})
        font = str(settings.get('danmaku_font') or '')
        size = int(settings.get('danmaku_font_size') or self.BASE_FONT_SIZE)
        resolve_scales = getattr(config, 'danmaku_emoticon_scales', None)
        scales = resolve_scales(settings) if resolve_scales is not None else None
        style = font, size, scales
        if style == self._host_style:
            return
        if scales is None:
            self.apply_style(font, size)
        else:
            self.apply_style(font, size, emoticon_scales=scales)
        self._host_style = style

    def begin_replay_section(self):
        self.flush_playback_events()
        self._scroll_animation.stop()
        self._replay_section = True
        self._section_scroll = self.body.verticalScrollBar().value()
        self._scroll_revision += 1

    @property
    def playback_batch_limit(self):
        return min(self.PLAYBACK_BATCH, self.PLAYBACK_BACKLOG - len(self._playback_events))

    def playback_backlog(self, now):
        return (len(self._playback_events),
                max(0, now - self._playback_events[0][0]) * 1000 if self._playback_events else 0)

    def queue_playback_events(self, events, now):
        self._playback_events.extend((now, event) for event in events)
        if self._playback_events and not self._playback_flush.isActive():
            self._playback_flush.start(32)

    def _flush_playback_batch(self):
        # Keep the GUI responsive if arrivals briefly exceed one batch.
        count = min(self.PLAYBACK_BATCH, len(self._playback_events))
        if not count:
            return
        timeline = getattr(self, 'match_gui_timeline', None)
        if timeline is not None:
            started = timeline.begin()
            _, age_ms = self.playback_backlog(time.monotonic())
            timeline.point('chat.sidebar_oldest_ms', started[0], round(age_ms, 1))
        self.add_events(self._playback_events.popleft()[1] for _ in range(count))
        if timeline is not None:
            timeline.end('chat.sidebar_flush', started, count)
        if self._playback_events:
            self._playback_flush.start(4)

    def flush_playback_events(self):
        self._playback_flush.stop()
        if self._playback_events:
            events = [event for _, event in self._playback_events]
            self._playback_events.clear()
            self.add_events(events)

    def clear(self):
        self._playback_flush.stop()
        self._playback_events.clear()
        return super().clear()

    def _restore_scroll_state(self, state):
        if self._replay_section:
            self._scroll_restore_id += 1
            self._follow_tail = True
            self.body.verticalScrollBar().setValue(self._section_scroll)
            return
        if self._scroll_animation.state() == QPropertyAnimation.Running and state[0]:
            self._scroll_animation.setEndValue(self.body.verticalScrollBar().maximum())
            return
        super()._restore_scroll_state(state)

    def end_replay_section(self):
        self._replay_section = False
        self._update_bottom_button()
        bar = self.body.verticalScrollBar()
        if motion.enabled():
            self._scroll_animation.setStartValue(bar.value())
            self._scroll_animation.setEndValue(bar.maximum())
            self._scroll_animation.start()
        else:
            bar.setValue(bar.maximum())

    def add_event(self, event):
        if hasattr(super(), 'add_events'):
            return super().add_event(event)
        self._legacy_entry_fields = self._source_fields(event)
        try:
            super().add_event(event)
            self._blocks[-1].update(self._legacy_entry_fields)
        finally:
            self._legacy_entry_fields = None

    def add_events(self, events):
        append = getattr(super(), 'add_events', None)
        if append is not None:
            return append(events)
        for event in events:
            self.add_event(event)

    def _event_entry(self, event):
        entry = super()._event_entry(event)
        entry.update(self._source_fields(event))
        return entry

    @staticmethod
    def _source_fields(event):
        return dict(source_room=str(event.get('source_room') or ''),
                    source_label=str(event.get('source_label') or ''),
                    _replay_divider=bool(event.get('_replay_divider')))

    def set_source_display(self, display):
        if display == self.source_display:
            return
        self.source_display = display
        self.viewer.context.set_setting(self.SOURCE_DISPLAY_SETTING, display)
        if self._blocks:
            self._render_all()

    def _source_avatar(self, room):
        row = self.viewer.rows.get(room)
        face = row.avatar.pixmap() if row is not None else None
        cached, rendition = self._source_avatars.get(room, (None, None))
        if face is None or face.isNull():
            face = cached if room in self._source_avatars else load_room_avatar(room)
        if face is None or face.isNull():
            self._source_avatars[room] = None, None
            return None
        size = self._font_size() + 4
        dpr = self.body.viewport().devicePixelRatioF()
        signature = face.cacheKey(), size, dpr
        key = f'match-source-avatar:{room.encode().hex()}'
        if signature != rendition or key not in self._images:
            image = circular_pixmap(face, round(size * dpr))
            image.setDevicePixelRatio(dpr)
            self._images[key] = image
            self._register_image(key, image)
            self._source_avatars[room] = face, signature
        return key, size

    def _medal_html(self, medal):
        # Use the host's inline badge position before the sender's name.
        avatar = medal.get('_match_source_avatar')
        if avatar is None:
            return super()._medal_html(medal)
        key, size, label = avatar
        return (f'<img src="{escape(key, quote=True)}" width="{size}" height="{size}" '
                f'alt="{escape(label, quote=True)}" style="vertical-align:middle">&#160;'
                + super()._medal_html(medal))

    def _block_html(self, entry):
        if self._legacy_entry_fields is not None:
            entry = dict(entry, **self._legacy_entry_fields)
        if entry.get('_replay_divider'):
            width = max(1, self.body.viewport().width() - 24)
            line = QImage(width, 80, QImage.Format_ARGB32)
            line.fill(Qt.transparent)
            painter = QPainter(line)
            painter.setPen(QPen(theme.qcolor(theme.TEXT1), 1))
            font = QFont(self.body.font())
            font.setPixelSize(theme.FONT_CONTROL)
            painter.setFont(font)
            text = entry.get('text', '')
            half = painter.fontMetrics().horizontalAdvance(text) / 2 + 12
            painter.drawLine(0, 40, max(0, int(width / 2 - half)), 40)
            painter.drawLine(min(width, int(width / 2 + half)), 40, width, 40)
            painter.drawText(line.rect(), Qt.AlignCenter, text)
            painter.end()
            key = 'replay-separator-' + str(abs(hash(text)))
            self._register_image(key, line)
            return f'<p align="center" style="margin:0;"><img src="{key}" width="{width}" height="80"></p>'
        room, label = entry.get('source_room'), entry.get('source_label')
        if self.source_display == 'avatar' and room and label:
            avatar = self._source_avatar(room)
            if avatar is not None:
                entry = dict(entry, uname=entry['uname'].removeprefix(f'【{label}】 '),
                             medal=dict(entry['medal'], _match_source_avatar=(*avatar, label)))
        return super()._block_html(entry)

    def eventFilter(self, watched, event):
        if watched is self.body.viewport() and event.type() == QEvent.Resize:
            if event.size().width() != event.oldSize().width():
                self._divider_resize.start(0)
        return super().eventFilter(watched, event)

    def _resize_dividers(self):
        document = self.body.document()
        width = max(1, self.body.viewport().width() - 24)
        scroll_state = self._scroll_state()
        for index, entry in enumerate(self._blocks):
            if not entry.get('_replay_divider'):
                continue
            block = document.findBlockByNumber(index)
            cursor = QTextCursor(block)
            cursor.movePosition(QTextCursor.NextCharacter, QTextCursor.KeepAnchor)
            image = cursor.charFormat().toImageFormat()
            if image.isValid() and image.width() != width:
                self._block_html(entry)  # Replace this separator's image resource only.
                image.setWidth(width)
                cursor.setCharFormat(image)
        self._restore_scroll_state(scroll_state)

    def _message_clicked(self, index, position):
        if not 0 <= index < len(self._blocks) or self._blocks[index].get('_replay_divider'):
            return
        self._scroll_revision += 1
        self._scroll_trim_remainder = 0.0
        self._follow_tail = False
        self._update_bottom_button()
        self.body._action_block = self.body.document().findBlockByNumber(index)
        self.body.viewport().update()
        def finished():
            self.body._action_block = None
            self.body._hover_at(QPointF(self.body.viewport().mapFromGlobal(QCursor.pos())))
        self.viewer.send_console.show_chat_actions(self._blocks[index], position, finished)
