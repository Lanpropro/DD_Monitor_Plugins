"""Dedicated Qt recording, archive, review and task workspace."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from threading import Event
import time

from PySide6.QtCore import Qt, QSignalBlocker, QTimer, QUrl, QSize, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QFrame, QLineEdit,
    QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QListView, QListWidget, QListWidgetItem, QPushButton, QScrollBar, QSizePolicy, QSplitter, QStackedWidget, QTabWidget,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QMessageBox)

from ddm import theme
from ddm.playback_controls import DanmakuSettingsButton
from ddm.search import matches_query
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import SelectControl, ActionButton, AnimatedMenu, ElidedLabel, SettingsSlider, SettingsValueLabel, TitleLabel

from .media import ACTIVE, probe, scan_directory, prepare_snapshot, export_clip, export_ranges, thumbnail
from .hls import preview_options
from .timeline import TimeInput, timecode
from .library_widgets import LibraryHeader, MediaCard, MediaGrid, date_range, media_kind, media_type
from .home_dashboard import RecordingHome
from .home_review import HomeReview
from .review_library import ReviewAvatar, ReviewLibrary
from .review_layout import (PANE_NAMES, WIDE_REVIEW, PlaybackRateSlider, ReviewInspectorTabs, ReviewLayout,
                            ReviewPlaybackBar, ReviewScreen, ReviewSurface, inspector_page)
from .review_timeline import ReviewTimeline
from .shortcut_bindings import ShortcutBindings
from .review_audio import ReviewAudio
from .review_export import ReviewExport
from .library_tools import LibraryTools
from .highlights import HighlightReader, sc_weights
from .review_highlight_cards import ReviewHighlightCards
from .review_chat_settings import MATERIAL_CHAT_DEFAULTS, ReviewChatPopup
from .selections import restore_ranges, enabled_ranges
from .live_markers import import_recorded_markers, recover_recorded_markers
from .chat import ChatReader, trim_events, write_json, write_ass
from .chat_render import ReplayChat
from .replay_diagnostics import replay_trace
from .chat_model import ChatDelegate, ChatModel

STATES = {'idle': '未录制', 'recording': '录制中', 'buffering': '缓存中',
          'monitoring': '监控中', 'preparing': '准备录制',
          'stopping': '收尾中', 'reconnecting': '等待重连', 'queued': '等待中',
          'running': '处理中', 'done': '已完成', 'failed': '失败',
          'cancelling': '正在取消', 'cancelled': '已取消', 'interrupted': '已中断'}
def clock(seconds):
    return timecode(seconds, milliseconds=True)


def button(text, callback, box):
    widget = ActionButton(text)
    widget.setMinimumHeight(theme.CONTROL_HEIGHT)
    widget.clicked.connect(callback)
    box.addWidget(widget)
    return widget


def table(headers):
    tree = QTreeWidget()
    tree.setHeaderLabels(headers)
    tree.setRootIsDecorated(False)
    tree.setAlternatingRowColors(False)
    tree.setUniformRowHeights(True)
    tree.setMouseTracking(True)
    tree.setTextElideMode(Qt.ElideRight)
    tree.setSelectionBehavior(QAbstractItemView.SelectRows)
    tree.setSelectionMode(QAbstractItemView.SingleSelection)
    tree.header().setSectionResizeMode(QHeaderView.Interactive)
    tree.header().setDefaultSectionSize(160)
    tree.header().setMinimumSectionSize(110)
    tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
    tree.header().setStretchLastSection(False)
    return tree


class Preview(QWidget):
    clicked = Signal()
    positionChanged = Signal(float)

    def __init__(self, source_url, interactive=False, *, separate_super_chat=False, trace_surface='',
                 wait_for_playback=False):
        super().__init__()
        self.source_url = source_url
        self.interactive = interactive
        self.setMinimumSize(280, 100)
        from PySide6.QtGui import QColor, QPalette
        palette = self.palette()
        palette.setColor(QPalette.Window, QColor('#05070a'))
        self.setPalette(palette)
        self.setAutoFillBackground(True)
        self.setAttribute(Qt.WA_NativeWindow)
        self.core = None
        self.wait_for_playback = wait_for_playback
        self.playback_started = None
        self.start_paused = False
        self.super_chats = None
        if separate_super_chat:
            from .replay_super_chat import ReplaySuperChats
            self.super_chats = ReplaySuperChats(self)
        self.chat = ReplayChat(self, replay_trace(trace_surface))
        self.chat_error = ''
        self.chat_timer = QTimer(self)
        self.chat_timer.setTimerType(Qt.PreciseTimer)
        self.chat_timer.setInterval(16)
        self.chat_timer.timeout.connect(self.tick_chat)

    def mouseReleaseEvent(self, event):
        if not self.interactive and event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def tick_chat(self):
        if self.core is not None and self.isVisible() and not self.starting_playback():
            trace = self.chat.trace
            position = None
            if trace:
                trace.begin()
            try:
                position = self.position()
                if trace:
                    trace.mark('Preview.position')
                self.positionChanged.emit(position)
                if trace:
                    trace.mark('Preview.positionChanged')
                self.chat.update(position)
                if trace:
                    trace.mark('ReplayChat.update')
                if self.super_chats is not None:
                    self.super_chats.update_at(position - self.chat.offset)
                    if trace:
                        trace.mark('ReplaySuperChats.update_at')
                self.chat_error = ''
            except Exception as error:
                self.chat_error = str(error)
            finally:
                if trace:
                    trace.finish(position, enabled=self.chat.enabled, events=len(self.chat.events),
                                 overlays=len(self.chat.visible), layers=self.chat.layer_count,
                                 error=bool(self.chat_error))

    def hideEvent(self, event):
        if self.super_chats is not None:
            self.super_chats.hide()
        super().hideEvent(event)

    def load(self, path):
        self.stop()
        if self.chat.trace:
            self.chat.trace.reset()
        from .preview_runtime import retain_qt_ui_library
        retain_qt_ui_library()
        # Reuse the host's bundled libmpv, loader setup and safe embedded options.
        from ddm.player import EMBEDDED_OPTIONS
        import mpv
        # Like the wall player, release WASAPI on mpv's core thread before
        # destroying the player. Retaining it can tear down Qt's COM apartment.
        self.core = mpv.MPV(wid=str(int(self.winId())), mute=True, volume=50, pause=self.start_paused,
                            keep_open=True, gapless_audio=False,
                            **EMBEDDED_OPTIONS, **preview_options(path),
                            **({'input_default_bindings': False, 'input_vo_keyboard': True,
                                'input_cursor': True, 'input_builtin_dragging': False} if self.interactive else {}))
        if not self.interactive:
            self.core.register_key_binding('MBTN_LEFT', 'cycle pause')
        if self.wait_for_playback:
            # The mpv event thread only signals this load. A replaced core cannot
            # wake polling for its successor while the new decoder is starting.
            started = self.playback_started = Event()
            self.core.event_callback('playback-restart')(lambda _event: started.set())
        self.core.play(self.source_url(path))
        self.chat_timer.start()

    def starting_playback(self):
        return self.playback_started is not None and not self.playback_started.is_set()

    def stop(self):
        self.chat_timer.stop()
        self.playback_started = None
        if self.super_chats is not None:
            self.super_chats.reset()
        if self.core is not None:
            self.chat.clear()
            self.core.command("stop")
            self.core.terminate()
            self.core = None

    def position(self):
        return float(self.core.time_pos or 0) if self.core is not None else 0

    def seek(self, seconds):
        if self.core is not None:
            self.core.seek(float(seconds), 'absolute+exact')


class Workspace(QWidget):
    review_chat_style_changed = Signal(object)
    review_sc_changed = Signal(bool)
    review_source_changed = Signal()
    closed = Signal()

    def __init__(self, owner):
        super().__init__(owner.context.window)
        self.owner = owner
        self.service = owner.service
        self.hub = owner.hub
        self.keyboard = ShortcutBindings(self.hub.preferences, self.hub.save, getattr(owner, 'action', None))
        self.current = None
        self.pending_review = ''
        self.pending_entry = None
        self.chat_anchor = None
        self.sources_data = {}
        self.active_sources = {}
        self.active_paths = set()
        self.live_source = None
        self.pending_live = None
        self.loaded_duration = 0
        self.resume_position = None
        self.heat_future = None
        self.heat_reader = None
        self.heat_signature = None
        self.heat_next_check = 0
        self.pending_project = None
        self.review_endpoints = set()
        self.setWindowTitle('DDCut Replay · 录制与切片')
        self.selection_playing = False
        self.task_signature = None
        self.setObjectName('replayWorkspace')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.apply_workspace_stylesheet()
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 10)
        root.setSpacing(10)
        self.header = QHBoxLayout()
        self.header_title = QLabel('录制与切片')
        self.header_title.setObjectName('replayWorkspaceTitle')
        self.header.addWidget(self.header_title, 1)
        self.header_actions = QWidget()
        actions = QHBoxLayout(self.header_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        button('录制设置', self.settings, actions)
        self.task_button = button('后台任务', self.toggle_tasks, actions)
        self.projects_button = button('剪辑工程', self.show_projects, actions)
        button('封面制作', self.open_cover, actions)
        button('外部输入', self.show_inputs, actions)
        self.task_button.setCheckable(True)
        self.header.addWidget(self.header_actions)
        root.addLayout(self.header)
        self.content = QSplitter(Qt.Horizontal)
        root.addWidget(self.content, 1)
        self.tabs = QTabWidget()
        self.tabs.setObjectName('PluginTabs')
        self.tabs.tabBar().hide()
        self.content.addWidget(self.tabs)
        self.build_library()
        self.build_review()
        self.build_projects()
        from .rtmp_page import RtmpPage
        self.rtmp_page = RtmpPage(self)
        self.library_review.addWidget(self.rtmp_page)
        self.build_tasks()
        self.library_review.currentChanged.connect(self.update_workspace_header)
        self.library_review.currentChanged.connect(self.cancel_pending_review)
        self.library_review.currentChanged.connect(self.leave_home_review)
        self.library_review.currentChanged.connect(self.leave_review_audio)
        self.library_review.currentChanged.connect(lambda _index: self.review_source_changed.emit())
        self.update_workspace_header()
        self.content.setStretchFactor(0, 1)
        self.status = QLabel()
        self.status.setObjectName('replayStatus')
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        status = QHBoxLayout()
        status.addWidget(self.status, 1)
        self.status_action = button('打开所在位置', self.open_reported_export, status)
        self.status_action.hide()
        self.reported_export = None
        root.addLayout(status)
        self.status.hide()
        self.home_frame_timer = QTimer(self)
        self.home_frame_timer.setSingleShot(True)
        self.home_frame_timer.timeout.connect(self.load_home_frame)
        self.home_volume_timer = QTimer(self)
        self.home_volume_timer.setSingleShot(True)
        self.home_volume_timer.timeout.connect(lambda: self.guard(self.hub.save))
        self.review_preferences_timer = QTimer(self, singleShot=True, interval=350)
        self.review_preferences_timer.timeout.connect(lambda: self.guard(self.hub.save))
        self.preview_timer = QTimer(self)
        self.preview_timer.setInterval(200)
        self.preview_timer.timeout.connect(self.tick_preview)
        self.preview_timer.start()
        self.refresh_sources()
        self.apply_control_palette()
        theme.signals().changed.connect(self.apply_theme)

    def apply_theme(self, *_):
        self.apply_workspace_stylesheet()
        self.apply_control_palette()

    def apply_workspace_stylesheet(self):
        # Buttons, tabs, hints, inputs and marker lists use the host's components.
        # Media cards, the task table and time input need styles absent from host QSS.
        panel = theme.CONTENT
        stage = theme.BG
        # Match the host Tile backdrop; tint the surface, never its controls.
        tint = theme.qcolor(theme.BG)
        backdrop = f'rgba({tint.red()}, {tint.green()}, {tint.blue()}, 0.84)'
        self.setStyleSheet(f'''
            QWidget#replayWorkspace {{background: {backdrop};}}
            QLabel#replayWorkspaceTitle {{
                color: {theme.TEXT1}; font-size: {theme.FONT_HEADING + 4}px; font-weight: 700;
            }}
            #replayReview, #replayReviewHeader, #replayProjectHeader {{background: transparent; border: none;}}
            #replayReviewHeader QPushButton {{
                background: transparent; border: 1px solid transparent; border-radius: 6px; color: {theme.TEXT2};
            }}
            #replayReviewHeader QPushButton:hover {{background: {theme.CONTENT_HOVER};}}
            #replayReviewHeader QPushButton:checked {{color: {theme.ACCENT}; border-bottom-color: {theme.ACCENT};}}
            #replayReviewHeader QPushButton:focus {{border-color: {theme.ACCENT};}}
            #replayProjectHeader QPushButton[breadcrumb="true"] {{
                background: transparent; border: none; color: {theme.ACCENT}; padding: 0 3px;
            }}
            #replayProjectHeader QPushButton[breadcrumb="true"]:hover {{background: {theme.CONTENT_HOVER};}}
            #replayReviewHeader QPushButton[breadcrumb="true"] {{color: {theme.ACCENT}; padding: 0 3px;}}
            QSplitter#replayReviewLayout::handle, QSplitter#replayReviewPanes::handle {{
                background: transparent; border: none;
            }}
            #replayInspector, #replayLibrarySidebar, #replayTimelinePanel, #replayReviewPlayer, #replayRecordingRow {{
                background: {panel}; border: 1px solid {theme.BORDER}; border-radius: {theme.RADIUS_MD}px;
            }}
            #replayRecordingHome, #replayDashboard {{background: transparent; border: 0;}}
            #replayHomeSection, QPushButton#replayOverviewMetric {{
                background: transparent; border: 1px solid {theme.BORDER}; border-radius: {theme.RADIUS_MD}px; padding: 0;
            }}
            QPushButton#replayOverviewMetric:hover, QPushButton#replayOverviewMetric:focus {{
                border-color: {theme.ACCENT};
            }}
            QLabel#replayHomePlaceholder {{background: {stage}; color: {theme.TEXT3};}}
            QLabel#replayHomeFeedback {{color: {theme.ACCENT};}}
            QLabel#replayOverviewValue {{
                color: {theme.TEXT1}; font-size: 23px; font-weight: 650;
            }}
            #replaySelection {{background: {panel};}}
            #replayReview QTabWidget::pane {{border: none; background: {panel};}}
            #replayInspector QTabBar::tab {{
                margin: 0; padding: 6px 0; background: {theme.CONTENT_HOVER};
                border: 1px solid {panel}; border-radius: 5px;
            }}
            #replayInspector QTabBar::tab:selected {{color: {theme.ACCENT}; background: {theme.ACCENT_SOFT};}}
            #projectAssetRail {{
                background: {theme.BG};
                border: 1px solid {theme.BORDER};
                border-radius: 7px;
            }}
            #projectAssetRail QWidget {{background: transparent;}}
            #replayInspector #projectCaptionTabs::tab {{
                margin: 0 14px 0 0; padding: 5px 8px;
                background: transparent; color: {theme.TEXT2};
                border: 0; border-bottom: 2px solid transparent; border-radius: 0;
            }}
            #replayInspector #projectCaptionTabs::tab:selected {{
                border-bottom-color: {theme.ACCENT}; color: {theme.ACCENT}; background: transparent;
            }}
            #replayWorkspace QTreeWidget#projectCaptionList {{
                background: {theme.BG}; border: 1px solid {theme.BORDER}; border-radius: 7px;
            }}
            #replayWorkspace QTreeWidget#projectCaptionList::item {{
                height: 30px; padding: 0 5px; color: {theme.TEXT2}; border-bottom: 1px solid {theme.BORDER};
            }}
            #replayWorkspace QTreeWidget#projectCaptionList::item:selected {{
                background: {theme.ACCENT_SOFT}; color: {theme.TEXT1};
            }}
            #replayWorkspace QPushButton#PrimaryButton[projectPrimary="true"] {{
                border-radius: 7px;
            }}
            #projectCaptionPreset {{
                background: {theme.CONTENT}; color: {theme.TEXT1};
                border: 1px solid {theme.BORDER_STRONG}; border-radius: 7px; padding: 5px;
            }}
            #projectCaptionPreset:hover, #projectCaptionPreset:checked {{
                background: {theme.ACCENT_SOFT}; border-color: {theme.ACCENT};
            }}
            #projectCaptionPreset:focus {{border-color: {theme.ACCENT};}}
            #projectCaptionPreset[captionPresetGold="true"] {{
                color: #ffe281; background: #40392a;
            }}
            #projectCaptionPreset[captionPresetGold="true"]:hover,
            #projectCaptionPreset[captionPresetGold="true"]:checked {{
                background: #514530; border-color: {theme.ACCENT};
            }}
            #replayWorkspace QFrame[projectSidebar="true"] QTabBar,
            #replayWorkspace QFrame[projectSidebar="true"] QPushButton,
            #replayWorkspace QFrame[projectSidebar="true"] QComboBox,
            #replayWorkspace QFrame[projectSidebar="true"] QAbstractSpinBox,
            #replayWorkspace QFrame[projectSidebar="true"] QLineEdit,
            #replayWorkspace QFrame[projectSidebar="true"] QPlainTextEdit,
            #replayWorkspace QFrame[projectSidebar="true"] QCheckBox,
            #replayWorkspace QFrame[projectSidebar="true"] QTreeView,
            #replayWorkspace QFrame[projectSidebar="true"] QLabel[objectName=""] {{
                font-size: {theme.FONT_BODY}px;
            }}
            #replayWorkspace QFrame[projectSidebar="true"] #SettingsHint {{
                font-size: {theme.FONT_CONTROL}px;
            }}
            #replayReview QListWidget#FollowList, #replayReview QListView#FollowList {{border-radius: 8px;}}
            #replayHighlightCards {{background: transparent; border: 0; outline: none;}}
            #replayHighlightCards::item, #replayHighlightCards::item:selected {{background: transparent;}}
            #replayHighlightCard {{
                background: {theme.CONTENT_HOVER}; border: 1px solid {theme.BORDER}; border-radius: 6px;
            }}
            #replayHighlightCard[selected="true"] {{background: {theme.ACCENT_SOFT}; border-color: {theme.ACCENT};}}
            #replayWorkspace QTreeWidget {{
                background: {theme.CONTENT}; color: {theme.TEXT1};
                border: 1px solid {theme.BORDER}; border-radius: {theme.RADIUS_MD}px;
                font-size: {theme.FONT_BODY}px; outline: none;
            }}
            #replayWorkspace QTreeWidget::item {{
                height: 44px; padding: 0 12px; color: {theme.TEXT2};
                border-bottom: 1px solid {theme.BORDER};
            }}
            #replayWorkspace QListWidget#replayMediaGrid {{
                background: transparent; border: none; outline: none;
                font-size: {theme.FONT_BODY}px;
            }}
            #replayWorkspace QListWidget#replayMediaGrid::item {{
                background: {theme.CONTENT}; border: 1px solid {theme.BORDER};
                border-radius: {theme.RADIUS_MD}px; padding: 0;
            }}
            #replayWorkspace QListWidget#replayMediaGrid::item:hover {{background: {theme.CONTENT_HOVER};}}
            #replayWorkspace QListWidget#replayMediaGrid::item:selected {{
                background: {theme.ACCENT_SOFT}; border-color: {theme.ACCENT};
            }}
            QLabel#replayMediaTitle {{
                color: {theme.TEXT1}; font-size: {theme.FONT_BODY}px; font-weight: 600;
            }}
            QLabel#replayShortcutText {{color: {theme.TEXT1}; font-size: {theme.FONT_BODY}px; font-weight: 600;}}
            QLabel#replayShortcutArrow {{color: {theme.TEXT2}; font-size: {theme.FONT_HEADING}px;}}
            QListWidget#replayMaterialList {{
                background: transparent; border: 0; outline: none;
                font-size: {theme.FONT_BODY}px;
            }}
            QListWidget#replayMaterialList::item, QListWidget#replayMaterialList::item:selected {{
                background: transparent; border: none;
            }}
            #replayMaterialCard {{
                background: {stage}; border: 1px solid {theme.BORDER}; border-radius: {theme.RADIUS_MD}px;
            }}
            #replayMaterialCard[active="true"] {{background: {theme.ACCENT_SOFT}; border-color: {theme.ACCENT};}}
            #replayMaterialTitle {{color: {theme.TEXT1}; font-size: {theme.FONT_BODY}px; font-weight: 650;}}
            #replayMaterialKind {{
                color: {theme.TEXT2}; background: {theme.CONTENT_HOVER}; border-radius: 4px;
                font-size: {theme.FONT_CAPTION}px; padding: 0 5px;
            }}
            #replayMaterialKind[live="true"] {{color: {theme.PINK};}}
            #replayMaterialAuthor, #replayMaterialRecordedAt {{color: {theme.TEXT3}; font-size: {theme.FONT_CAPTION}px;}}
            #replayReviewAvatar[placeholder="true"] {{
                background: {theme.CONTENT_HOVER}; color: {theme.TEXT2}; border-radius: 8px; font-weight: 650;
            }}
            QLabel#replayMediaCover {{
                background: {theme.BG}; color: {theme.TEXT3};
                border-radius: {theme.RADIUS_MD}px;
            }}
            QPushButton#replayCardAction {{
                padding: 0; border-radius: 6px; color: {theme.TEXT1};
                background: {theme.CONTENT_HOVER}; border: 1px solid {theme.BORDER};
            }}
            QPushButton#replayCardAction:hover, QPushButton#replayCardAction:focus {{
                border-color: {theme.ACCENT}; background: {theme.ACCENT_SOFT};
            }}
            #replayWorkspace QTreeWidget::item:hover {{background: {theme.CONTENT_HOVER}; color: {theme.TEXT1};}}
            #replayWorkspace QTreeWidget::item:selected {{background: {theme.ACCENT_SOFT}; color: {theme.ACCENT};}}
            #replayWorkspace QHeaderView::section {{
                background: {theme.CONTENT}; color: {theme.TEXT3};
                border: none; border-bottom: 1px solid {theme.BORDER}; padding: 10px 12px;
                font-size: {theme.FONT_CONTROL}px; font-weight: 600;
            }}
            #replayWorkspace QDoubleSpinBox, #replayWorkspace QDateEdit {{
                background: {theme.CONTENT}; color: {theme.TEXT1};
                border: 1px solid {theme.BORDER}; border-radius: {theme.RADIUS_MD}px; padding: 5px 8px;
            }}
            #replayWorkspace QDoubleSpinBox:focus {{border-color: {theme.ACCENT}; background: {theme.CONTENT_HOVER};}}
            #replayWorkspace QDoubleSpinBox::up-button, #replayWorkspace QDoubleSpinBox::down-button {{
                width: 18px; border: none; background: transparent;
            }}
            #replayWorkspace #replayStatus {{color: {theme.TEXT3}; font-size: {theme.FONT_CAPTION}px;}}
            #replayWorkspace #replayTasks {{background: {theme.CONTENT}; border: 1px solid {theme.BORDER}; border-radius: {theme.RADIUS_MD}px;}}
        ''')

    def apply_control_palette(self):
        from PySide6.QtGui import QPalette
        palette = self.timeline.palette()
        palette.setColor(QPalette.Text, theme.qcolor(theme.TEXT1))
        palette.setColor(QPalette.AlternateBase, theme.qcolor(theme.CONTENT_HOVER))
        palette.setColor(QPalette.Highlight, theme.qcolor(theme.ACCENT))
        self.timeline.setPalette(palette)

        # The host's light-mode primary-button rule otherwise makes disabled
        # labels white on the disabled white background.
        for primary in (self.open_button, self.review_project):
            primary.setStyleSheet(f'QPushButton#PrimaryButton[updateAction="true"]:disabled {{color: {theme.TEXT3};}}')

    def page(self, name):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        self.tabs.addTab(page, name)
        return page, layout

    def build_library(self):
        self.library_page, layout = self.page('录制与切片')
        self.filters = LibraryHeader(self.import_media, self.refresh_all)
        self.category = self.filters.category
        self.category.valueChanged.connect(self.refresh_library)
        self.search = self.filters.search
        self.search.textChanged.connect(self.filter_library)
        self.library_review = QStackedWidget()
        # Hidden browse/review pages must not impose their size on the active view.
        self.library_review.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        layout.addWidget(self.library_review, 1)
        home_preview = Preview(self.owner.preview_server.source_url, separate_super_chat=True, trace_surface='home',
                               wait_for_playback=True)
        home_preview.setMinimumSize(0, 0)
        self.home = RecordingHome(self, home_preview)
        self.library_review.addWidget(self.home)
        self.recording_panel = self.home.recording_panel
        self.shortcuts = self.home.shortcuts
        self.review_origin = self.home
        self.listing = QWidget()
        self.listing.setMinimumWidth(300)
        list_box = QVBoxLayout(self.listing)
        list_box.setContentsMargins(0, 0, 0, 0)
        self.library_review.addWidget(self.listing)
        navigation = QHBoxLayout()
        button('← 首页', self.show_home, navigation)
        navigation.addStretch()
        list_box.addLayout(navigation)
        list_box.addWidget(self.filters)
        self.library_stack = QStackedWidget()
        history = QWidget()
        history_box = QVBoxLayout(history)
        history_box.setContentsMargins(0, 0, 0, 0)
        history_box.addWidget(self.library_stack, 1)
        list_box.addWidget(history, 1)
        self.library = MediaGrid()
        self.library.setAccessibleName('本地录像与切片')
        self.library.itemActivated.connect(lambda *_: None if self.library_tools.batch.isChecked() else self.open_selected())
        self.library_stack.addWidget(self.library)
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.setContentsMargins(0, 0, 0, 0)
        empty_card = QFrame()
        empty_card.setObjectName('NotificationSettingsGroup')
        empty_card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        empty_box = QVBoxLayout(empty_card)
        empty_box.setContentsMargins(24, 24, 24, 24)
        empty_box.setSpacing(12)
        empty_box.addStretch()
        self.library_empty = QLabel()
        self.library_empty.setObjectName('SettingsTitle')
        self.library_empty.setWordWrap(True)
        self.library_empty.setAlignment(Qt.AlignCenter)
        empty_box.addWidget(self.library_empty)
        self.library_empty_hint = QLabel()
        self.library_empty_hint.setObjectName('SettingsHint')
        self.library_empty_hint.setWordWrap(True)
        self.library_empty_hint.setAlignment(Qt.AlignCenter)
        empty_box.addWidget(self.library_empty_hint)
        empty_box.addStretch()
        empty_layout.addWidget(empty_card)
        self.library_empty_page = empty
        self.library_stack.addWidget(empty)
        self.library_footer = QWidget()
        row = QHBoxLayout(self.library_footer)
        row.setContentsMargins(0, 0, 0, 0)
        self.open_button = ActionButton('打开录像')
        self.open_button.setObjectName('PrimaryButton')
        self.open_button.setProperty('updateAction', True)
        self.open_button.clicked.connect(self.open_library_selection)
        row.addWidget(self.open_button)
        self.folder_button = ActionButton('打开所在位置')
        self.folder_button.clicked.connect(self.open_library_folder)
        row.addWidget(self.folder_button)
        self.library_tools = LibraryTools(self, history_box)
        row.addWidget(self.library_tools.manage_button)
        row.addStretch()
        history_box.insertWidget(history_box.indexOf(self.library_stack) + 1, self.library_footer)
        self.library_footer.hide()
        self.library.itemSelectionChanged.connect(self.update_library_actions)

    def build_review(self):
        self.review_page = self.library_page
        self.review_panel = ReviewSurface()
        self.review_panel.setObjectName('replayReview')
        self.review_panel.setAttribute(Qt.WA_StyledBackground)
        layout = QVBoxLayout(self.review_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.library_review.addWidget(self.review_panel)
        self.review_panel.hide()
        header = QWidget(objectName='replayReviewHeader')
        self.review_header = row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        self.review_home_link = button('首页', self.show_home, row)
        self.review_home_link.setProperty('breadcrumb', True)
        self.review_home_separator = QLabel('›', objectName='SettingsHint')
        row.addWidget(self.review_home_separator)
        self.review_home_link.hide()
        self.review_home_separator.hide()
        self.review_back = button('首页', self.return_from_review, row)
        self.review_back.setProperty('breadcrumb', True)
        row.addWidget(QLabel('›', objectName='SettingsHint'))
        heading = ElidedLabel('素材预览')
        heading.setObjectName('SettingsBreadcrumb')
        row.addWidget(heading, 1)
        self.review_tasks = button('后台任务', self.toggle_tasks, row)
        self.review_tasks.setCheckable(True)
        self.review_settings = DanmakuSettingsButton()
        self.review_settings.setAccessibleName('插件设置')
        self.review_settings.setToolTip('插件设置')
        self.review_settings.clicked.connect(lambda: self.open_plugin_settings(preview=True))
        row.addWidget(self.review_settings)
        layout.addWidget(header)
        self.review_layout = ReviewLayout(self.hub.preferences, lambda: self.guard(self.hub.save))
        layout.addWidget(self.review_layout, 1)
        self.review_assets = ReviewLibrary()
        self.review_assets.openRequested.connect(self.open_review_material)
        self.review_assets.menuRequested.connect(self.show_review_material_menu)
        self.review_assets.minimize.clicked.connect(lambda: self.toggle_review_materials(False))
        middle = QFrame(objectName='replayReviewPlayer')
        self.review_player = middle
        middle_box = QVBoxLayout(middle)
        middle_box.setContentsMargins(8, 5, 8, 8)
        middle_box.setSpacing(6)
        self.review_title = ElidedLabel('尚未打开录像')
        self.review_title.setObjectName('SettingsTitle')
        self.review_title.setTextFormat(Qt.PlainText)
        self.review_title.setMinimumWidth(64)
        self.review_identity = identity = QHBoxLayout()
        identity.setSpacing(8)
        identity.addWidget(self.review_title, 1)
        self.review_avatar = ReviewAvatar(18, middle)
        self.review_avatar.hide()
        identity.addWidget(self.review_avatar)
        self.review_author = ElidedLabel()
        self.review_author.setObjectName('SettingsHint')
        self.review_author.setTextFormat(Qt.PlainText)
        self.review_author.setMaximumWidth(140)
        self.review_author.hide()
        identity.addWidget(self.review_author)
        self.review_state = ElidedLabel('请先选择素材')
        self.review_state.setObjectName('SettingsHint')
        self.review_state.setMaximumWidth(240)
        identity.addWidget(self.review_state)
        self.review_date = QLabel(objectName='SettingsHint')
        self.review_date.hide()
        identity.addWidget(self.review_date)
        self.review_folder = HomeReview.add_button(identity, '打开所在位置', 'open_folder', self.open_review_folder)
        self.review_restore = {}
        for key, icon, restore in (('materials', 'filter_all', self.toggle_review_materials),
                                   ('inspector', 'wall_settings', self.toggle_editor)):
            control = NavigationButton('展开' + PANE_NAMES[key], icon)
            control.clicked.connect(lambda _checked, restore=restore: restore(True))
            identity.insertWidget(0 if key == 'materials' else identity.count(), control)
            control.hide()
            self.review_restore[key] = control
        middle_box.addLayout(identity)
        self.full_preview = self.preview = Preview(self.owner.preview_server.source_url, separate_super_chat=True,
                                                  trace_surface='material')
        self.preview.setMinimumSize(0, 80)
        self.preview.clicked.connect(self.toggle_play)
        self.preview.positionChanged.connect(self.update_review_playhead)
        self.review_screen = ReviewScreen(self.preview)
        middle_box.addWidget(self.review_screen, 1)
        self.review_playback = controls = ReviewPlaybackBar(self.review_screen)
        transport, overlays = controls.transport, controls.options
        self.review_skip_back = HomeReview.add_button(transport, '后退 5 秒（长按连跳）', 'skip_back',
                                                      lambda: self.skip_review(-5))
        self.play_button = HomeReview.add_button(transport, '播放', 'play', self.toggle_play)
        self.review_skip_forward = HomeReview.add_button(transport, '前进 5 秒（长按连跳）', 'skip_forward',
                                                         lambda: self.skip_review(5))
        for step in (self.review_skip_back, self.review_skip_forward):
            step.setAutoRepeat(True)
            step.setAutoRepeatDelay(340)
            step.setAutoRepeatInterval(125)
        audio = controls.audio_tools
        self.mute_button = HomeReview.add_button(audio, '开启声音', 'speaker_muted', self.toggle_mute)
        self.review_volume = SettingsSlider(fixed_width=False)
        self.review_volume.setRange(0, 100)
        self.review_volume.setFixedWidth(64)
        self.review_volume.setValue(int(self.hub.preferences.get('review_volume', 50)))
        self.review_volume.setAccessibleName('素材预览音量')
        self.review_volume.valueChanged.connect(self.set_review_volume)
        audio.addWidget(self.review_volume)
        self.review_volume_value = SettingsValueLabel(f'{self.review_volume.value()}%')
        audio.addWidget(self.review_volume_value)
        self.playback_rate = PlaybackRateSlider()
        self.playback_rate.valueChanged.connect(self.change_playback_rate)
        controls.rate_tools.addWidget(self.playback_rate)
        self.position_label = ElidedLabel('00:00:00.000 / 00:00:00.000')
        self.position_label.setMinimumWidth(0)
        self.position_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        controls.time.addWidget(self.position_label, 1)
        self.live_button = button('跳到最新', self.seek_live_edge, controls.time)
        self.live_button.hide()
        self.heat_status = QLabel('弹幕热度：尚未打开录像')
        self.heat_status.setObjectName('SettingsHint')
        self.heat_status.setWordWrap(True)
        self.timeline = ReviewTimeline(self.hub.preferences)
        self.review_audio = ReviewAudio(self.hub, self.service, self.timeline)
        self.timeline.seekRequested.connect(self.seek_position)
        self.timeline.rangeRequested.connect(self.select_range)
        self.timeline.endpointMoved.connect(self.set_review_point)
        self.timeline.endpointDragFinished.connect(self.apply_review_drag)
        timeline_panel = QFrame()
        timeline_panel.setObjectName('replayTimelinePanel')
        timeline_box = QVBoxLayout(timeline_panel)
        timeline_box.setContentsMargins(8, 6, 8, 6)
        timeline_box.setSpacing(3)
        timeline_box.addWidget(controls)
        marks, zoom = controls.annotation_tools, controls.zoom_tools
        self.review_mark = HomeReview.add_button(marks, '添加标记', 'pin', self.add_review_marker)
        self.review_in = HomeReview.add_button(marks, '设为入点', 'in_point', lambda: self.set_review_point(0))
        self.review_out = HomeReview.add_button(marks, '设为出点', 'out_point', lambda: self.set_review_point(1))
        self.review_clear = HomeReview.add_button(marks, '清除所选', 'clear', self.clear_review_annotations)
        self.review_clear_all = HomeReview.add_button(marks, '清除全部标记与当前选区', 'clear_all',
                                                       lambda: self.clear_review_annotations(all_items=True))
        self.timeline.annotationsChanged.connect(self.update_review_annotation_tools)
        self.update_review_annotation_tools()
        self.review_zoom_out = HomeReview.add_button(zoom, '缩小时间轴', 'zoom_out',
                                                     lambda: self.timeline.set_zoom(self.timeline.zoom / 2))
        self.zoom_label = QLabel('1×')
        self.zoom_label.setFixedWidth(44)
        self.zoom_label.setAlignment(Qt.AlignCenter)
        zoom.addWidget(self.zoom_label)
        self.review_zoom_in = HomeReview.add_button(zoom, '放大时间轴', 'zoom_in',
                                                    lambda: self.timeline.set_zoom(self.timeline.zoom * 2))
        self.review_zoom_fit = HomeReview.add_button(zoom, '显示完整素材（1×）', 'zoom_fit',
                                                     lambda: self.timeline.set_zoom(1))
        timeline_box.addWidget(self.timeline, 1)
        self.timeline_scroll = QScrollBar(Qt.Horizontal)
        self.timeline_scroll.setAccessibleName('时间轴可见范围')
        self.timeline_scroll.valueChanged.connect(self.timeline.set_view_start)
        self.timeline.viewChanged.connect(self.update_timeline_view)
        timeline_box.addWidget(self.timeline_scroll)
        self.inspector = QFrame()
        self.inspector.setObjectName('replayInspector')
        self.inspector.setMinimumWidth(300)
        inspector_layout = QVBoxLayout(self.inspector)
        inspector_layout.setContentsMargins(12, 12, 12, 12)
        inspector_layout.setSpacing(10)
        heading = QLabel('片段检查器')
        heading.setObjectName('SettingsTitle')
        inspector_header = QHBoxLayout()
        inspector_header.addWidget(heading, 1)
        self.inspector_minimize = HomeReview.add_button(inspector_header, '最小化片段检查器', 'collapse',
                                                        lambda: self.toggle_editor(False))
        inspector_layout.addLayout(inspector_header)
        self.tools = tools = QTabWidget()
        tools.setObjectName('PluginTabs')
        tools.setTabBar(ReviewInspectorTabs())
        inspector_layout.addWidget(tools, 1)
        inspector = QWidget()
        inspector.setObjectName('replaySelection')
        inspector_box = QVBoxLayout(inspector)
        inspector_box.setContentsMargins(4, 10, 4, 10)
        inspector_box.setSpacing(8)
        inspector_box.addWidget(QLabel('编辑选区', objectName='SectionLabel'))
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        self.inpoint, self.outpoint = TimeInput(), TimeInput()
        for index, (label, spin, key, icon) in enumerate((
                ('入点', self.inpoint, 'I', 'in_point'), ('出点', self.outpoint, 'O', 'out_point'))):
            spin.setRange(0, 0)
            spin.setAccessibleName(label)
            spin.setKeyboardTracking(True)
            spin.valueChanged.connect(lambda _value, index=index: self.review_input_changed(index))
            row = QHBoxLayout()
            HomeReview.add_button(row, f'用播放位置设置{label}（{key}）', icon,
                                  lambda _checked=False, index=index: self.set_review_point(index))
            row.addWidget(spin, 1)
            form.addRow(row)
        inspector_box.addLayout(form)
        self.selection_label = QLabel('尚未选择素材', objectName='SettingsHint')
        self.selection_label.setWordWrap(True)
        inspector_box.addWidget(self.selection_label)
        row = QHBoxLayout()
        row.addStretch()
        self.new_range_button = HomeReview.add_button(row, '新建选区', 'plus', self.add_range)
        self.new_range_button.setEnabled(False)
        self.apply_range_button = HomeReview.add_button(row, '保存修改', 'save_range', self.apply_range)
        self.apply_range_button.setEnabled(False)
        inspector_box.addLayout(row)

        inspector_box.addSpacing(6)
        range_header = QHBoxLayout()
        range_header.addWidget(QLabel('已保存选区', objectName='SectionLabel'), 1)
        self.selection_button = HomeReview.add_button(range_header, '预览所选片段', 'play', self.play_selection)
        self.remove_range_button = HomeReview.add_button(range_header, '删除所选片段', 'clear', self.remove_range)
        self.move_range_up = HomeReview.add_button(range_header, '向上移动所选片段', 'move_up', lambda: self.move_range(-1))
        self.move_range_down = HomeReview.add_button(range_header, '向下移动所选片段', 'move_down', lambda: self.move_range(1))
        for action in (self.selection_button, self.remove_range_button, self.move_range_up, self.move_range_down):
            action.setEnabled(False)
        inspector_box.addLayout(range_header)
        self.range_empty = QLabel('还没有保存的选区', objectName='SettingsHint')
        inspector_box.addWidget(self.range_empty)
        self.range_list = QListWidget()
        self.range_list.setObjectName('FollowList')
        self.range_list.setAccessibleName('切片选区列表')
        self.range_list.currentRowChanged.connect(self.select_range)
        self.range_list.itemChanged.connect(self.range_toggled)
        self.range_list.hide()
        inspector_box.addWidget(self.range_list)
        self.ranges_all = QCheckBox('启用全部选区')
        self.ranges_all.setMinimumHeight(26)
        self.ranges_all.clicked.connect(self.toggle_all_ranges)
        self.ranges_all.hide()
        inspector_box.addWidget(self.ranges_all)
        self.range_summary = QLabel(objectName='SettingsHint')
        self.range_summary.setWordWrap(True)
        self.range_summary.hide()
        inspector_box.addWidget(self.range_summary)
        self.cut_export = ReviewExport(self)
        self.export_scope = self.cut_export.scope
        self.mode = self.cut_export.mode
        self.mode_help = self.cut_export.help
        self.encoding = self.cut_export.encoding
        self.burn_chat = self.cut_export.burn
        self.filename = self.cut_export.filename
        self.export_scope.currentIndexChanged.connect(self.export_scope_changed)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.encoding.changed.connect(self.save_encoding_options)
        self.burn_chat.toggled.connect(self.save_burn_options)
        inspector_box.addStretch()
        self.inspector_scroll = inspector_page(inspector)
        tools.addTab(self.inspector_scroll, '选区')
        inspector_actions = QHBoxLayout()
        self.export_button = HomeReview.add_button(inspector_actions, '生成切片…', 'cut', self.open_cut_export)
        self.export_button.setEnabled(False)
        self.review_project = button('新建工程', self.project_from_ranges, inspector_actions)
        self.review_project.setObjectName('PrimaryButton')
        self.review_project.setProperty('updateAction', True)
        self.review_project.setToolTip('用已启用选区新建工程')
        self.review_project.setEnabled(False)
        inspector_actions.setStretch(1, 1)
        inspector_layout.addLayout(inspector_actions)
        chat_page = QWidget()
        chat_box = QVBoxLayout(chat_page)
        self.review_chat = HomeReview.add_button(overlays, '画面弹幕', 'chat',
                                                 lambda: self.set_review_chat_enabled(self.review_chat.isChecked()))
        self.review_chat.setCheckable(True)
        self.review_chat.setToolTip('显示插件弹幕和已启用的醒目留言')
        self.review_chat_popup = ReviewChatPopup(self)
        self.review_chat_settings = HomeReview.add_button(overlays, '弹幕快捷设置', 'settings',
            lambda: self.review_chat_popup.open_at(self.review_chat_settings))
        filter_row = QHBoxLayout()
        self.chat_search = QLineEdit()
        self.chat_search.setPlaceholderText('搜索弹幕 / SC / 发送者')
        self.chat_search.textChanged.connect(self.filter_chat)
        filter_row.addWidget(self.chat_search, 1)
        self.chat_kind = SelectControl()
        self.chat_kind.setAccessibleName('弹幕类型')
        for label, kind in [('全部弹幕', 'all'), ('普通弹幕', 'danmaku'), ('SC 醒目留言', 'super_chat')]:
            self.chat_kind.addItem(label, kind)
        self.chat_kind.currentIndexChanged.connect(self.filter_chat)
        filter_row.addWidget(self.chat_kind)
        chat_box.addLayout(filter_row)
        self.chat_count = QLabel('暂无弹幕记录')
        self.chat_count.setObjectName('SettingsHint')
        self.chat_count.setWordWrap(True)
        chat_box.addWidget(self.chat_count)
        self.chat_model = ChatModel(self.preview.chat)
        self.chat_list = QListView()
        self.chat_list.setObjectName('FollowList')
        self.chat_list.setAccessibleName('录像弹幕与醒目留言')
        self.chat_list.setUniformItemSizes(True)
        self.chat_list.setModel(self.chat_model)
        self.chat_list.setItemDelegate(ChatDelegate(self.chat_list))
        self.chat_list.clicked.connect(self.seek_chat)
        chat_box.addWidget(self.chat_list, 1)
        self.chat_scope = SelectControl()
        self.chat_scope.setAccessibleName('弹幕导出范围')
        self.chat_scope.addItem('导出整份录像弹幕', 'all')
        self.chat_scope.addItem('导出当前选区弹幕', 'selection')
        chat_box.addWidget(self.chat_scope)
        row = QHBoxLayout()
        button('导出 JSON', lambda: self.export_chat('json'), row)
        button('导出 ASS', lambda: self.export_chat('ass'), row)
        chat_box.addLayout(row)
        tools.addTab(inspector_page(chat_page), '弹幕')
        highlights = QWidget()
        heat_box = QVBoxLayout(highlights)
        heat_box.addWidget(self.heat_status)
        self.heat_results = ReviewHighlightCards()
        self.heat_results.selected.connect(self.apply_highlight)
        self.heat_results.save_requested.connect(self.save_highlight)
        heat_box.addWidget(self.heat_results, 1)
        self.highlights_page = highlights
        tools.addTab(self.highlights_page, '亮点')
        self.review_layout.finish(timeline_panel, self.review_assets, middle, self.inspector)
        self.review_layout.upper.splitterMoved.connect(controls.arrange)
        self.review_layout.configurationChanged.connect(self.fit_review)
        self.review_panel.resized.connect(self.fit_review)
        self.mode_changed()
        for area in (middle, timeline_panel):
            self.keyboard.bind('play', area, self.toggle_play)
        for key, control in (('mark', self.review_mark), ('in', self.review_in), ('out', self.review_out)):
            self.keyboard.bind(key, self.review_panel, lambda control=control: self.trigger_review_tool(control),
                               repeat=False)
        self.timeline.bind_seek_shortcuts(self.keyboard)
        middle.setFocusPolicy(Qt.StrongFocus)

    def build_projects(self):
        self.project_page = QWidget()
        box = QVBoxLayout(self.project_page)
        box.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        title = QLabel('剪辑工程')
        title.setObjectName('SettingsTitle')
        row.addWidget(title)
        self.project_search = QLineEdit()
        self.project_search.setPlaceholderText('搜索工程标题或备注')
        self.project_search.textChanged.connect(self.filter_projects)
        row.addWidget(self.project_search, 1)
        button('新建工程', self.new_project, row)
        button('打开工程文件', self.import_project, row)
        button('← 首页', self.show_home, row)
        box.addLayout(row)
        hint = QLabel('工程引用外部文件；在编辑器中编排片段、图文、画中画与音频。素材由外部软件管理。')
        hint.setObjectName('SettingsHint')
        hint.setWordWrap(True)
        box.addWidget(hint)
        self.project_list = table(['工程', '最近编辑', '时长', '片段', '备注'])
        self.project_list.setAccessibleName('剪辑工程列表')
        self.project_list.setIconSize(QSize(72, 40))
        self.project_list.itemActivated.connect(lambda *_: self.open_project_selection())
        box.addWidget(self.project_list, 1)
        row = QHBoxLayout()
        self.open_project_button = button('打开工程', self.open_project_selection, row)
        self.delete_project_button = button('删除工程文件', self.delete_project, row)
        self.project_list.itemSelectionChanged.connect(self.sync_project_actions)
        self.sync_project_actions()
        row.addStretch()
        box.addLayout(row)
        self.library_review.addWidget(self.project_page)
        self.project_editor = None
        self.cover_editor = None

    def open_cover(self):
        if self.library_review.currentWidget() is self.cover_editor:
            return
        if self.cover_editor is None:
            from .cover_editor import CoverEditor
            self.cover_editor = CoverEditor(self)
            self.cover_editor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            self.cover_editor.backRequested.connect(self.return_from_cover)
            self.library_review.addWidget(self.cover_editor)
        self.cover_origin = self.library_review.currentWidget()
        project_document = None
        source = None
        if self.cover_origin is self.project_editor and self.project_editor.document:
            project_document = self.project_editor.document
            source = {'project': deepcopy(project_document.data)}
        elif self.cover_origin is self.review_panel and self.current:
            source = deepcopy(self.current)
        def open_page():
            self.cover_editor.open_source(source, project_document)
            if source:
                self.cover_editor.time.setValue(self.project_editor.position if project_document else self.preview.position())
            if self.project_editor is not None:
                self.project_editor.shutdown_preview()
            self.cover_review_pause = self.preview.core.pause if self.preview.core else True
            if self.preview.core:
                self.preview.core.pause = True
            self.filters.hide()
            self.library_review.setCurrentWidget(self.cover_editor)
            if source and not self.cover_editor.document.data['background']:
                self.cover_editor.capture()
        self.guard(open_page)

    def return_from_cover(self):
        origin = getattr(self, 'cover_origin', self.home)
        self.library_review.setCurrentWidget(origin)
        if origin is self.project_editor:
            self.project_editor.refresh()
            self.project_editor.request_preview()
        elif origin is self.review_panel and self.current:
            if self.preview.core:
                self.preview.core.pause = self.cover_review_pause
            else:
                self.review(self.current, live_source=self.live_source)
        elif origin is self.listing:
            self.show_library()

    def show_inputs(self):
        if self.cover_editor is not None:
            self.cover_editor.shutdown()
        self.save_last_review()
        self.preview.stop()
        self.current, self.live_source = None, None
        if self.project_editor is not None:
            self.project_editor.shutdown_preview()
        self.filters.hide()
        self.library_review.setCurrentWidget(self.rtmp_page)
        self.rtmp_page.refresh()

    def show_projects(self):
        if self.cover_editor is not None:
            self.cover_editor.shutdown()
        self.save_last_review()
        self.preview.stop()
        self.current, self.live_source = None, None
        if self.project_editor is not None:
            self.project_editor.shutdown_preview()
        self.filters.hide()
        self.library_review.setCurrentWidget(self.project_page)
        self.refresh_projects()

    def project_rows(self):
        from .project import read_project
        folder = self.hub.root / 'projects'
        paths = list(folder.glob('*.ddcut.json')) if folder.is_dir() else []
        paths += [Path(path) for path in self.hub.preferences.get('project_paths', [])]
        rows = []
        for path in dict.fromkeys(paths):
            try:
                data = read_project(path)
                rows.append((path, data))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(rows, key=lambda row: row[1].get('updated_at', 0), reverse=True)

    def open_recent_project(self):
        from .project import ProjectDocument
        rows = self.project_rows()
        if rows:
            path, data = rows[0]
            existing = self.project_editor.document if self.project_editor is not None else None
            self.open_project_document(existing if existing and existing.path == path and existing.data == data
                                       else ProjectDocument(path, data))
        else:
            self.new_project()

    def refresh_projects(self):
        from .project import duration
        self.project_list.clear()
        for path, data in self.project_rows():
            item = QTreeWidgetItem([data['title'], datetime.fromtimestamp(data.get('updated_at', 0)).strftime('%Y-%m-%d %H:%M'),
                                   timecode(duration(data)), str(len(data['clips'])), data.get('note', '')])
            item.setData(0, Qt.UserRole, str(path))
            item.setToolTip(0, str(path))
            if data['clips']:
                source = data['media'][data['clips'][0]['source']]
                cover = source.get('cover_path')
                if cover and Path(cover).is_file():
                    item.setIcon(0, QIcon(cover))
            self.project_list.addTopLevelItem(item)
        self.filter_projects()

    def filter_projects(self, *_):
        query = self.project_search.text()
        for index in range(self.project_list.topLevelItemCount()):
            item = self.project_list.topLevelItem(index)
            item.setHidden(not matches_query(item.text(0) + ' ' + item.text(4), query))
        current = self.project_list.currentItem()
        if current and current.isHidden():
            self.project_list.setCurrentItem(None)
        self.sync_project_actions()

    def selected_project(self):
        selected = self.project_list.selectedItems()
        return selected[0] if selected and not selected[0].isHidden() else None

    def sync_project_actions(self):
        selected = self.selected_project() is not None
        self.open_project_button.setEnabled(selected)
        self.delete_project_button.setEnabled(selected)

    def new_project(self, *_):
        from .project import new_project, ProjectDocument
        data = new_project(free_tracks=True)
        path = self.hub.root / 'projects' / (data['id'] + '.ddcut.json')
        document = ProjectDocument(path, data)
        self.guard(document.save)
        self.open_project_document(document)

    def open_project_document(self, document):
        if self.project_editor is None:
            from .project_editor import ProjectEditor
            self.project_editor = ProjectEditor(self)
            self.project_editor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            self.project_editor.backRequested.connect(self.show_projects)
            self.project_editor.task_button.setChecked(self.task_button.isChecked())
            self.library_review.addWidget(self.project_editor)
        self.save_last_review()
        self.preview.stop()
        self.current, self.live_source = None, None
        self.filters.hide()
        self.library_review.setCurrentWidget(self.project_editor)
        self.project_editor.open_document(document)

    def open_project_selection(self):
        from .project import ProjectDocument
        item = self.selected_project()
        if item:
            self.guard(lambda: self.open_project_document(ProjectDocument(item.data(0, Qt.UserRole))))

    def import_project(self):
        from .project import ProjectDocument
        path, _ = QFileDialog.getOpenFileName(self, '打开剪辑工程', '', '剪辑工程 (*.ddcut.json *.json)')
        if path:
            def load():
                document = ProjectDocument(path)
                paths = self.hub.preferences.setdefault('project_paths', [])
                if str(Path(path).resolve()) not in paths:
                    paths.append(str(Path(path).resolve()))
                    self.hub.save()
                self.open_project_document(document)
            self.guard(load)

    def delete_project(self):
        item = self.selected_project()
        if not item:
            return
        path = Path(item.data(0, Qt.UserRole))
        if QMessageBox.question(self, '删除工程', '删除此工程JSON文件？引用的视频、图片与音频会保留。') == QMessageBox.Yes:
            if self.project_editor is not None:
                self.project_editor.discard_document(path)
            self.guard(lambda: path.unlink())
            paths = self.hub.preferences.get('project_paths', [])
            self.hub.preferences['project_paths'] = [entry for entry in paths if Path(entry) != path]
            self.hub.save()
            self.refresh_projects()

    def project_from_ranges(self):
        if not self.current:
            return
        ranges = enabled_ranges(self.current)
        if not ranges or any(item['end'] <= item['start'] for item in ranges):
            self.report('请先启用至少一个有效选区。')
            return
        self.start_project_from_ranges(ranges)

    def start_project_from_ranges(self, ranges):
        from .project_media import inspect_file
        if self.pending_project:
            return
        source = deepcopy(self.current)
        ffmpeg = self.service.options()['ffmpeg']
        def inspect(job):
            info = inspect_file(job, ffmpeg, source['path'], self.hub.root / 'work')
            return {**info, **source, 'type': 'video', 'has_audio': info['has_audio']}
        job = self.hub.submit('从选区创建工程', 'project_source', inspect)
        self.pending_project = job, ranges
        self.report('正在读取来源文件信息…')

    def finish_project_source(self):
        if not self.pending_project or not self.pending_project[0].future.done():
            return
        from .project import new_project, append_clip, ProjectDocument
        job, ranges = self.pending_project
        self.pending_project = None
        if job.state != 'done':
            self.report(job.message)
            return
        info = job.result
        data = new_project(info.get('title', '录像')+' · 剪辑工程', free_tracks=True)
        data['media'][info['path']] = info
        for item in ranges:
            append_clip(data, info['path'], item['start'], item['end'])
        document = ProjectDocument(self.hub.root / 'projects' / (data['id']+'.ddcut.json'), data)
        document.save()
        self.open_project_document(document)

    def build_tasks(self):
        # A shared side pane resizes the native video surface instead of covering it.
        self.task_panel = QFrame()
        self.task_panel.setObjectName('replayTasks')
        self.task_panel.setMinimumWidth(270)
        self.task_panel.setFrameShape(QFrame.StyledPanel)
        layout = QVBoxLayout(self.task_panel)
        row = QHBoxLayout()
        row.addWidget(QLabel('后台任务'), 1)
        button('关闭', lambda: self.toggle_tasks(False), row)
        layout.addLayout(row)
        note = QLabel('关闭面板或返回画面墙，任务仍会继续。')
        note.setObjectName('SettingsHint')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.tasks = table(['任务', '状态', '进度', '结果/说明'])
        layout.addWidget(self.tasks, 1)
        self.cancel_task_button = button('取消所选任务', self.cancel_task, layout)
        self.open_result_button = button('打开成品所在位置', self.open_result, layout)
        self.tasks.itemSelectionChanged.connect(self.sync_task_actions)
        self.sync_task_actions()
        self.content.addWidget(self.task_panel)
        self.task_panel.hide()

    def toggle_tasks(self, checked=None):
        if checked is None:
            checked = self.task_panel.isHidden()
        self.task_panel.setVisible(checked)
        self.task_button.setChecked(checked)
        self.review_tasks.setChecked(checked)
        if self.project_editor is not None:
            self.project_editor.task_button.setChecked(checked)
        if checked:
            self.refresh_tasks()
            self.content.setSizes([max(480, self.width() - 350), 320])
        self.fit_review()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_workspace_header()
        if hasattr(self, 'task_panel'):
            self.update_media_layout()

    def update_workspace_header(self):
        page = self.library_review.currentWidget()
        editing = page in (self.review_panel, self.project_editor)
        self.header_title.setVisible(not editing)
        self.header_actions.setVisible(not editing and page not in (self.listing, self.home))
        for action in self.header_actions.findChildren(QPushButton, options=Qt.FindDirectChildrenOnly):
            action.setVisible(page is not self.review_panel or action is self.task_button)
        self.fit_workspace_header()

    def fit_workspace_header(self):
        available = self.contentsRect().width() - self.layout().contentsMargins().left() - self.layout().contentsMargins().right()
        required = self.header_title.sizeHint().width() + self.header_actions.sizeHint().width() + self.header.spacing()
        self.header.setDirection(QHBoxLayout.TopToBottom if available < required else QHBoxLayout.LeftToRight)

    def show_home(self):
        from_review = self.library_review.currentWidget() is self.review_panel
        returning_path = self.current['path'] if from_review and self.current else None
        returning_position = self.preview.position() if returning_path else 0
        self.show_browse_page(self.home)
        self.refresh_home()
        watch = self.home.watch
        if returning_path and watch.entry and watch.entry['path'] == returning_path:
            watch.update_position(returning_position, paused=True)
        self.home_frame_timer.start(0)

    def browse_library(self, category, *, calendar=False):
        self.library_tools.calendar_toggle.setChecked(False)
        self.library_tools.date_filter.setChecked(False)
        self.library_tools.batch.setChecked(False)
        self.search.clear()
        self.category.setValue(category)
        self.library_tools.calendar_toggle.setChecked(calendar)
        self.show_library()

    def show_library(self):
        self.show_browse_page(self.listing)
        self.refresh_library(if_changed=True)

    def return_from_review(self):
        if self.review_origin is self.listing:
            self.show_library()
        else:
            self.show_home()

    def show_browse_page(self, page):
        returning_from_review = self.library_review.currentWidget() is self.review_panel
        returning_to_home = returning_from_review and page is self.home
        self.save_last_review()
        if returning_to_home:
            self.preview.stop()
            self.home.watch.set_candidate(None)
        self.pending_live = None
        self.cancel_pending_review()
        if self.cover_editor is not None:
            self.cover_editor.shutdown()
        if self.project_editor is not None:
            self.project_editor.shutdown_preview()
        self.library_review.setCurrentWidget(page)
        self.filters.show()
        self.update_media_layout()
        if self.preview.core:
            self.preview.core.pause = True
        if returning_from_review:
            self.report('')
            if page is self.listing:
                target = self.library_stack.currentWidget()
                (target if isinstance(target, MediaGrid) else self.search).setFocus()

    def save_last_review(self):
        if ((self.library_review.currentWidget() is not self.review_panel
             and self.preview is not self.home.watch.preview) or not self.current
                or self.live_source or media_kind(self.current) == 'clip'
                or self.current['path'] in self.active_paths or self.resume_position is not None):
            return
        core = self.preview.core
        if core is None or self.preview.starting_playback() or core.time_pos is None or core.seeking:
            return
        position = 0 if core.eof_reached else round(self.preview.position(), 3)
        last = {'path': self.current['path'], 'position': position}
        if last != self.hub.preferences.get('last_home_review'):
            self.hub.preferences['last_home_review'] = last
            self.guard(self.hub.save)

    def cancel_pending_review(self, *_):
        self.pending_review = ''
        self.pending_entry = None
        self.pending_live = None

    def fail_review_request(self):
        home = self.pending_entry and self.pending_entry[2]
        snapshot = self.pending_review and not self.pending_entry
        self.cancel_pending_review()
        if home:
            self.home.watch.placeholder.setText('无法读取录像')
        elif snapshot:
            self.review_state.setText('无法准备已写完的录制分段')

    def refresh_home(self):
        previous = self.home.watch.entry
        self.home.set_entries(self.hub.entries, self.active_paths, self.hub.preferences.get('last_home_review', {}))
        if self.home.watch.entry is not previous and self.home.isVisible():
            self.home_frame_timer.start(0)

    def load_home_frame(self):
        watch = self.home.watch
        if (self.home.isVisible() and self.home.watch_visible and watch.entry and not watch.ready
                and not self.pending_review and not self.pending_live):
            self.load_entry(watch.entry, start=watch.position, home=True, paused=True)

    def set_home_watch_visible(self, visible):
        if visible == self.home.watch_visible:
            return
        if not visible:
            if self.pending_entry and self.pending_entry[2]:
                self.cancel_pending_review()
            self.stop_home_review()
        self.home.set_watch_visible(visible)
        self.hub.preferences['home_watch_visible'] = visible
        self.guard(self.hub.save)
        if visible:
            self.home_frame_timer.start(0)

    def leave_home_review(self, *_):
        if self.library_review.currentWidget() is not self.home:
            self.stop_home_review()

    def stop_home_review(self):
        watch = self.home.watch
        if self.preview is watch.preview:
            self.save_last_review()
            self.preview.stop()
            self.preview = self.full_preview
            self.current = None
            self.resume_position = None
            watch.set_active(False)

    def select_home_entry(self, entry):
        watch = self.home.watch
        if watch.entry and watch.entry['path'] == entry['path']:
            if watch.ready or self.pending_review:
                return
            position = watch.position
        else:
            position = 0
        self.stop_home_review()
        watch.set_candidate(entry, position)
        self.home.highlight_current()
        if self.home.watch_visible:
            self.load_entry(entry, start=position, home=True, paused=True)

    def toggle_home_play(self):
        watch = self.home.watch
        if watch.ready:
            # A quick click can arrive before mpv finishes its initial seek.
            if self.resume_position is not None:
                position, paused = self.resume_position
                self.resume_position = position, not paused
            else:
                self.toggle_play()
        elif watch.entry:
            if self.pending_review and self.pending_entry and self.pending_entry[0] == watch.entry['path']:
                self.pending_entry = (watch.entry['path'], watch.position, True, False)
            else:
                self.load_entry(watch.entry, start=watch.position, home=True, paused=False)

    def toggle_home_mute(self):
        self.toggle_mute()
        if self.preview.core:
            self.home.watch.set_audio(self.preview.core.mute, self.preview.core.volume)

    def home_volume(self):
        return self.hub.preferences.get('home_volume', 50)

    def set_home_volume(self, level, *, unmute=True):
        self.hub.preferences['home_volume'] = level
        self.home_volume_timer.start(300)
        watch = self.home.watch
        core = watch.preview.core if watch.ready else None
        muted = not level or (True if core is None else not unmute and core.mute)
        if core is not None:
            core.volume = level
            core.mute = muted
        watch.set_audio(muted, level)

    def set_home_sc_enabled(self, enabled):
        self.hub.preferences['home_sc_enabled'] = enabled
        self.guard(self.hub.save)
        if self.preview is self.home.watch.preview and self.current:
            self.sync_chat_layers()

    def open_plugin_settings(self, *, preview=False, recording=False, preview_chat=False):
        from .home_settings import HomeSettings
        dialog = next((item for item in self.findChildren(HomeSettings) if item.isVisible()), None)
        if dialog is None:
            dialog = HomeSettings(self)
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.show()
        else:
            dialog.raise_()
            dialog.activateWindow()
        if preview_chat:
            dialog.show_preview_chat()
        elif preview:
            dialog.show_preview_layout()
        elif recording:
            dialog.show_recording_settings()

    def seek_home(self, position):
        watch = self.home.watch
        if watch.ready and self.resume_position is None:
            self.seek_position(position)
        elif watch.ready:
            self.resume_position = position, self.resume_position[1]
        elif self.pending_review and self.pending_entry and self.pending_entry[2]:
            path, _, home, paused = self.pending_entry
            self.pending_entry = (path, position, home, paused)
        watch.update_position(position, paused=not watch.ready or bool(self.preview.core.pause))

    def toggle_home_chat(self, checked):
        if self.home.watch.ready:
            self.set_review_chat_enabled(checked)
            self.sync_home_review()

    def set_home_point(self, index, position=None):
        watch = self.home.watch
        if not watch.ready:
            return
        other = 1 - index
        # Dragging a handle stops at its counterpart. The I/O command can start a new draft.
        bound = watch.draft[other]
        if position is not None and bound is not None and (position >= bound if index == 0 else position <= bound):
            return
        watch.draft[index] = watch.position if position is None else position
        start, end = watch.draft
        if start is not None and end is not None:
            if end > start:
                self.set_selection(start, end)
            else:
                watch.draft[other] = None
        self.sync_home_review()
        if position is None:
            watch.timeline.select_annotation(endpoint=index)
            label = '已设入点' if index == 0 else '已设出点'
            watch.show_feedback(f'{label} · {timecode(watch.draft[index], milliseconds=True)}')

    def clear_home_annotations(self, *, all_items=False):
        watch = self.home.watch
        if not watch.ready:
            return
        timeline = watch.timeline
        markers = self.current.get('markers', [])
        mark_ids = set(range(len(markers))) if all_items else timeline.selected_markers
        endpoints = {index for index, value in enumerate(watch.draft)
                     if value is not None and (all_items or index in timeline.selected_endpoints)}
        count = len(mark_ids) + len(endpoints)
        if not count:
            return
        if mark_ids:
            markers[:] = [marker for index, marker in enumerate(markers) if index not in mark_ids]
            self.refresh_markers()
        draft = watch.draft.copy()
        for index in endpoints:
            draft[index] = None
        selected = self.current['selected_range']
        if endpoints and selected >= 0:
            self.current['ranges'].pop(selected)
            self.current['selected_range'] = -1
            self.refresh_ranges()
        elif mark_ids:
            self.hub.save()
        if endpoints:
            self.selection_playing = False
        watch.draft = draft
        timeline.select_annotation()
        self.sync_home_review()
        watch.show_feedback(f'已清除 {count} 项')

    def sync_home_review(self, *_):
        watch = self.home.watch
        if not watch.ready or self.preview is not watch.preview:
            return
        timeline = watch.timeline
        if timeline.duration != self.timeline.duration:
            timeline.set_duration(self.timeline.duration, reset=True)
        timeline.markers = self.timeline.markers
        timeline.selected_range = self.timeline.selected_range
        timeline.set_selection(self.timeline.start, self.timeline.end)
        timeline.heat_points = self.timeline.heat_points if watch.heat.isChecked() else []
        watch.heat.setToolTip(self.heat_status.text())
        watch.chat.blockSignals(True)
        watch.chat.setChecked(self.current.get('chat_enabled', True) and not self.current.get('chat_burned'))
        watch.chat.setEnabled(bool(self.current.get('danmaku_path')) and not self.current.get('chat_burned'))
        watch.chat.blockSignals(False)
        timeline.endpoints = tuple(watch.draft)
        watch.update_annotation_controls()
        timeline.update()

    def open_project_from_home(self):
        span = self.home.watch.selection_span()
        if span is not None:
            start, end = span
            self.guard(lambda: self.start_project_from_ranges([{'start': start, 'end': end}]))

    def open_full_from_home(self):
        watch = self.home.watch
        if not watch.entry or not Path(watch.entry['path']).is_file():
            self.browse_library('archive')
            return
        if watch.ready:
            paused = self.resume_position[1] if self.resume_position is not None else self.preview.core.pause
            self.review(self.current, start=watch.position, paused=paused)
        else:
            self.load_entry(watch.entry, start=watch.position, paused=True)

    def toggle_editor(self, checked):
        if checked and not self.task_panel.isHidden():
            self.toggle_tasks(False)
        self.review_layout.set_panel('inspector', checked, self.review_panel.width())

    def toggle_review_materials(self, checked):
        self.review_layout.set_panel('materials', checked, self.review_panel.width())
        (self.review_assets.search if checked else self.review_player).setFocus()

    def fit_review(self):
        if self.library_review.currentWidget() is not self.review_panel:
            return
        materials, player, inspector = self.review_layout.fit(self.review_panel.width(), not self.task_panel.isHidden())
        titlebar = self.review_identity if player else self.review_header
        for key, expanded in (('materials', materials), ('inspector', inspector)):
            control = self.review_restore[key]
            if control.parentWidget() is not titlebar.parentWidget():
                if player:
                    titlebar.insertWidget(0 if key == 'materials' else titlebar.count(), control)
                else:
                    titlebar.insertWidget(titlebar.indexOf(self.review_tasks), control)
            control.setVisible(not expanded)
        self.tools.setVisible(inspector)
        self.review_playback.alignment_timer.start()

    def refresh_review_materials(self):
        if self.library_review.currentWidget() is not self.review_panel:
            return
        archive = sorted((entry for entry in self.hub.entries
                          if entry['path'] not in self.active_paths and media_kind(entry) != 'clip'),
                         key=lambda entry: entry.get('created_at') or 0, reverse=True)
        live = [{**entry, 'state_label': STATES[entry['state']]} for entry in self.active_sources.values()]
        self.review_assets.set_entries(archive, live)

    def open_review_material(self, kind, identity):
        if kind == 'live':
            entry = self.active_sources.get(identity)
            if not entry:
                return
            self.prepare_review(entry)
        else:
            entry = next((row for row in self.hub.entries if row['path'] == identity), None)
            if not entry or media_kind(entry) == 'clip':
                return
            self.load_entry(entry)
        self.review_assets.filter()
        if self.review_panel.width() < WIDE_REVIEW:
            self.toggle_review_materials(False)

    def open_review_folder(self):
        if self.current:
            self.open_folder(self.current['path'])

    def set_review_metadata(self, entry):
        room = entry.get('room') or {}
        self.review_avatar.set_author(entry, room)
        name = str(room.get('uname') or '')
        self.review_author.setText(name)
        self.review_author.setToolTip(name)
        self.review_author.setVisible(bool(name))
        recorded_at = date_range(entry)
        self.review_date.setText(recorded_at.split('\n')[0])
        self.review_date.setToolTip(recorded_at)
        self.review_date.show()

    def show_review_material_menu(self, path, position):
        entry = next((item for item in self.hub.entries if item['path'] == path), None)
        if entry is None:
            return
        menu = AnimatedMenu(self)
        menu.addAction('打开所在位置', lambda: self.open_folder(path))
        if not self.current or self.current['path'] != path:
            menu.addSeparator()
            menu.addAction('从历史记录移除', lambda: self.library_tools.remove(False, entries=[entry]))
            menu.addAction('删除文件…', lambda: self.library_tools.remove(True, entries=[entry]))
        try:
            menu.exec(position)
        finally:
            menu.deleteLater()

    def set_material_heat_option(self, key, value):
        if self.current:
            self.current[key] = value
            self.heat_next_check = 0
            self.guard(self.hub.save)

    def set_highlight_weight(self, key, value):
        self.hub.preferences[key] = value
        self.heat_next_check = 0
        self.guard(self.hub.save)

    def highlight_options(self):
        return (self.current.get('heat_threshold', 80), self.current.get('heat_keywords', ''),
                self.material_chat_option('danmaku_offset'), sc_weights(self.hub.preferences))

    def refresh_highlights(self):
        if not self.current:
            return
        if self.current.get('danmaku_error'):
            self.heat_status.setText('弹幕记录未完整保存：' + self.current['danmaku_error'])
            return
        if self.heat_future is not None:
            if not self.heat_future.done():
                return
            future, reader = self.heat_future, self.heat_requested_reader
            self.heat_future = None
            try:
                result = future.result()
            except Exception as error:
                self.heat_status.setText('弹幕分析失败：' + str(error))
                return
            options = self.highlight_options()
            if reader is self.heat_reader and options == self.heat_requested_options:
                if result.get('video_burned') and not self.current.get('chat_burned'):
                    self.current['chat_burned'] = True
                    self.current['chat_enabled'] = False
                    self.sync_chat_layers()
                    self.burn_chat.setChecked(False)
                    self.burn_chat.setEnabled(False)
                    self.review_state.setText(media_type(self.current) + ' · 画面已含弹幕')
                    self.hub.save()
                self.chat_model.events = result.get('events', [])
                self.preview.chat.set_events(self.chat_model.events)
                self.filter_chat()
                self.timeline.heat_points = result['points']
                self.timeline.heat_threshold = result['threshold']
                self.timeline.update()
                self.heat_results.replace(result['peaks'], self.current['ranges'])
                self.heat_results.setVisible(bool(result['peaks']))
                if result['peaks']:
                    status = f"{len(result['peaks'])} 个亮点"
                elif result['events']:
                    status = '暂无符合条件的亮点'
                else:
                    status = '这段录像未收到可回放的弹幕。'
                self.heat_status.setText(status)
        if time.monotonic() < self.heat_next_check:
            return
        self.heat_next_check = time.monotonic() + 2
        path = self.current.get('danmaku_path')
        if not path:
            self.heat_status.setText('此录像没有弹幕记录。仅新录制的切片素材支持热度分析；旧录像和原版录制无法补回。')
            return
        try:
            info = Path(path).stat()
        except OSError as error:
            self.heat_status.setText('无法读取弹幕记录：' + str(error))
            return
        options = self.highlight_options()
        signature = (path, info.st_size, info.st_mtime_ns, self.current['duration'], options)
        if signature == self.heat_signature:
            return
        self.heat_signature = signature
        self.heat_requested_reader = self.heat_reader
        self.heat_requested_options = options
        keywords = options[1].replace('，', ',').split(',')
        if not self.heat_results.count():
            self.heat_status.setText('正在分析弹幕…')
        self.heat_future = self.hub.pool.submit(self.heat_reader.analyze, path,
            list(self.current.get('segments', [])), self.current['duration'], options[0],
            [word.strip() for word in keywords if word.strip()], options[2], options[3])

    def apply_highlight(self, peak):
        if not self.current or peak is None:
            return
        self.select_range(-1)
        self.review_endpoints = {0, 1}
        self.set_range_inputs(peak['start'], min(self.current['duration'], peak['end']))
        self.refresh_selection()
        self.seek_position(peak['start'])

    def save_highlight(self, peak):
        if not self.current:
            return
        start, end = peak['start'], min(self.current['duration'], peak['end'])
        match = next((index for index, item in enumerate(self.current['ranges'])
                      if round(item['start'], 3) == round(start, 3) and round(item['end'], 3) == round(end, 3)), None)
        if match is None:
            self.add_range(start, end)
            self.report('已创建亮点选区')
        else:
            self.select_range(match)
        self.seek_position(start)

    def fill_identity(self, grid, item, entry):
        room = entry.get('room') or {}
        search = ' '.join(str(value) for value in (entry.get('title', ''), entry.get('path', ''),
                          media_type(entry), *[room.get(key, '') for key in ('platform', 'uname', 'title', 'room_id')]))
        item.setData(Qt.UserRole + 1, search)
        path = entry['path']
        card = MediaCard(entry, lambda _: self.open_card(item, entry), lambda _: self.open_folder(path),
                         lambda anchor: self.show_card_menu(item, anchor))
        card.actions.setEnabled(not self.library_tools.batch.isChecked())
        if self.library_tools.stats:
            from .library_data import identity
            info = self.library_tools.stats['entries'].get(identity(path))
            if info:
                card.set_file_info(info)
        elif entry.get('size') is not None:
            card.set_file_info({'bytes': entry['size']})
        item.setToolTip(card.toolTip())
        grid.setItemWidget(item, card)

    def open_card(self, item, entry):
        self.library.setCurrentItem(item)
        self.load_entry(entry)

    def show_card_menu(self, item, anchor):
        self.library.setCurrentItem(item)
        menu = AnimatedMenu(self)
        self.library_tools.add_manage_actions(menu)
        try:
            menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        finally:
            menu.deleteLater()

    def update_media_layout(self):
        self.library.reflow()

    def refresh_all(self):
        self.library_tools.next_check = 0
        self.refresh_sources()
        self.scan()

    def filter_library(self, *_):
        query = self.search.text().strip()
        visible = 0
        entries = {entry['path']: entry for entry in self.hub.entries}
        for index in range(self.library.count()):
            item = self.library.item(index)
            content = str(item.data(Qt.UserRole + 1) or '')
            match = matches_query(content, query) and self.library_tools.matches(entries.get(item.data(Qt.UserRole), {}))
            item.setHidden(not match)
            if not match:
                item.setSelected(False)
            visible += match
        self.filters.count.setText(f'{visible} 项')
        filtered = query or self.library_tools.date_filter.isChecked()
        empty = '暂无已生成切片' if self.category.value() == 'clip' else '暂无历史录像'
        self.library_empty.setText('没有找到匹配的录像' if filtered else empty)
        self.library_empty_hint.setText('调整搜索关键词、分类或日期筛选。' if filtered else '导入录像，或刷新录制目录。')
        self.library_stack.setCurrentWidget(self.library_tools.calendar_scroll if self.library_tools.calendar_toggle.isChecked()
                                            else self.library if visible else self.library_empty_page)
        self.update_library_actions()
        self.library_tools.refresh()

    def update_library_actions(self):
        if not hasattr(self, 'library_tools'):
            return
        selected = len(self.library_tools.selected()) == 1
        self.open_button.setText('打开切片' if self.category.value() == 'clip' else '打开录像')
        self.open_button.setEnabled(selected)
        self.folder_button.setEnabled(selected)
        self.library_footer.setVisible(self.library_tools.batch.isChecked() or self.library_tools.calendar_toggle.isChecked())

    def open_library_selection(self):
        self.open_selected()

    def set_selection(self, start, end):
        if not self.current or end <= start:
            return
        if self.current['selected_range'] < 0:
            self.add_range(start, end)
        else:
            self.set_range_inputs(start, end)
            self.apply_range()

    def set_range_inputs(self, start, end):
        for widget, value in ((self.inpoint, start), (self.outpoint, end)):
            blocked = widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(blocked)

    def range_inputs(self):
        return self.inpoint.value(), self.outpoint.value()

    def update_timeline_view(self):
        self.timeline_scroll.blockSignals(True)
        self.timeline_scroll.setRange(0, round(max(0, self.timeline.duration - self.timeline.span) * 1000))
        self.timeline_scroll.setPageStep(round(self.timeline.span * 1000))
        self.timeline_scroll.setValue(round(self.timeline.view_start * 1000))
        self.timeline_scroll.blockSignals(False)
        self.zoom_label.setText(f'{self.timeline.zoom:.3g}×')
        self.review_zoom_out.setEnabled(self.timeline.zoom > self.timeline.MIN_ZOOM)
        self.review_zoom_in.setEnabled(self.timeline.zoom < self.timeline.MAX_ZOOM)

    def play_selection(self):
        if self.current and self.selection_button.isEnabled():
            start, _ = self.current['selection']
            self.seek_position(start)
            if self.preview.core:
                self.preview.core.pause = False
                if self.resume_position is not None:
                    self.resume_position = (start, False)
                self.selection_playing = True

    def report(self, message):
        self.status.setText(str(message))
        self.status_action.hide()
        self.reported_export = None
        self.status.setVisible(bool(message))

    def report_export(self, path, message):
        self.report(message)
        self.reported_export = path
        self.status_action.setVisible(bool(path))

    def open_reported_export(self):
        if self.reported_export:
            self.open_folder(self.reported_export)

    def settings(self):
        self.open_plugin_settings(recording=True)

    def guard(self, callback):
        try:
            return callback()
        except Exception as error:
            self.report(error)
            return None

    def refresh_sources(self, *, periodic=False):
        def refresh():
            data = self.service.sources()
            self.sources_data = {item['source_id']: item for item in data}
            if hasattr(self.service, 'options'):
                pending = set(self.service.options().get('pending_outputs', []))
                if getattr(self, '_pending_outputs', set()) - pending:
                    self.scan()
                self._pending_outputs = pending
            self.active_paths = set()
            self.active_sources = {}
            records = []
            active_rooms = set()
            for entry in data:
                if entry['state'] not in ('recording', 'reconnecting', 'stopping'):
                    continue
                original = self._is_original_source(entry)
                requested = entry.get('active_recording_mode',
                                      entry.get('recording_mode', getattr(self.owner, 'capture_mode', '')))
                if entry['source_id'].startswith('rtmp:'):
                    requested = 'clip'
                mode = '原版录制' if original else '同时录制' if requested == 'both' else '切片录制'
                info = {}
                if not original and hasattr(self.service, 'live_recording'):
                    try:
                        info = self.service.live_recording(entry['source_id'], entry['session_id'])
                        self.active_paths.add(info['path'])
                        self.hub.add_entry(info)
                    except RuntimeError:
                        pass  # The first segment may still be sealing.
                entry = {**entry, **{key: info[key] for key in ('cover_path', 'path') if key in info}}
                self.active_sources[entry['source_id']] = entry
                active_rooms.add(str(entry['room'].get('room_id') or ''))
                records.append((entry, mode, STATES[entry['state']], '回看'))
            read_monitors = getattr(self.service, 'monitoring_status', None)
            if read_monitors:
                for monitor in read_monitors():
                    if monitor['room_id'] in active_rooms or monitor['state'] not in ('monitoring', 'preparing', 'failed'):
                        continue
                    room = {'room_id': monitor['room_id'], 'uname': monitor['name'], 'platform': monitor['platform']}
                    state = monitor['state']
                    entry = {'room': room, 'state': state, 'created_at': 0,
                             'display_room_id': monitor.get('display_room_id'), 'account_id': monitor.get('account_id'),
                             'live': monitor.get('live')}
                    room_label = f"房间号 {monitor['display_room_id'] or monitor['room_id']}"
                    label = '录制启动失败' if state == 'failed' else STATES[state]
                    records.append((entry, room_label, label, None))
            self.home.set_sources(tuple(records))
        self.guard(refresh)
        self.guard(lambda: self.refresh_library(if_changed=periodic))

    def open_recording_task(self, source_id, session_id):
        entry = self.active_sources.get(source_id)
        if not entry or entry['session_id'] != session_id:
            self.report('录制任务已变化，请刷新后重试。')
            return
        self.prepare_review(entry)

    def _is_original_source(self, entry):
        if entry['source_id'].startswith('rtmp:'):
            return False
        mode = entry.get('active_recording_mode', entry.get('recording_mode'))
        if mode is not None:
            return mode == 'normal'
        return getattr(self.owner, 'capture_mode', 'clip') == 'original'

    def prepare_review(self, entry=None):
        if entry is None:
            entry = next(iter(self.active_sources.values()), None)
        if not entry:
            return
        self.cancel_pending_review()
        self.open_recording(entry)

    def show_waiting_recording(self, entry, message):
        self.save_last_review()
        self.preview.stop()
        self.review_audio.reset()
        self.home.watch.set_active(False)
        self.preview = self.full_preview
        self.current = self.live_source = self.resume_position = None
        self.review_screen.set_paused(False)
        self.live_button.hide()
        self.review_folder.setEnabled(False)
        self.review_playback.setEnabled(False)
        self.review_layout.widget(1).setEnabled(False)
        self.inspector.setEnabled(False)
        room = entry['room']
        self.review_title.setText(room.get('title') or room.get('uname') or '当前录制')
        self.review_title.setToolTip('')
        self.set_review_metadata(entry)
        self.review_state.setText(message)
        self.show_review_page('live', entry['source_id'])
        self.report(message)

    def open_recording_snapshot(self, entry):
        identity = (entry['source_id'], entry['session_id'])
        try:
            snapshot = self.service.snapshot(*identity)
        except RuntimeError as error:
            if str(error) == '尚无已封口分段，请稍后重试':
                if self.pending_live != identity:
                    self.show_waiting_recording(entry, '录制正在继续，正在等待首段写完…')
                self.pending_live = identity
                return
            self.pending_live = None
            self.report(error)
            return
        self.pending_live = None
        try:
            options = self.service.options()
            destination = Path(options['directory']) / 'ddcut_replay'
            self.show_waiting_recording(entry, '录制正在继续，正在准备已写完的分段…')
            job = self.hub.submit('生成回看副本', 'snapshot', prepare_snapshot,
                options['ffmpeg'], snapshot, destination, self.hub.root / 'work', lease=snapshot['lease'])
            self.pending_review = job.id
        except Exception as error:
            self.service.release(snapshot['lease'])
            self.review_state.setText('无法准备已写完的录制分段')
            self.report(error)

    def open_current_recording(self):
        if self.library_review.currentWidget() in (self.project_page, self.project_editor, self.cover_editor,self.rtmp_page):
            return
        entry = next(iter(self.active_sources.values()), None)
        if entry is not None:
            if self.live_source != (entry['source_id'], entry['session_id']):
                self.prepare_review(entry)
            else:
                self.show_review_page('live', entry['source_id'])
        elif self.current is None:
            self.tabs.setCurrentWidget(self.library_page)

    def open_recording(self, entry):
        if self._is_original_source(entry) or not hasattr(self.service, 'live_recording'):
            self.open_recording_snapshot(entry)
            return
        info = self.guard(lambda: self.service.live_recording(entry['source_id'], entry['session_id']))
        if info is None:
            identity = (entry['source_id'], entry['session_id'])
            if self.pending_live != identity:
                self.show_waiting_recording(entry, '录制正在继续，正在等待可回看的分段…')
            self.pending_live = identity
            return
        self.hub.add_entry(info)
        info = next(item for item in self.hub.entries if item['path'] == info['path'])
        self.review(info, live_source=(entry['source_id'], entry['session_id']))
        self.report(f"录制正在继续（{info.get('format', '').upper()}）；时间轴随可读分段增长，未封口尾段暂不显示。")

    def refresh_live(self):
        if self.pending_live is not None:
            source_id, session_id = self.pending_live
            entry = self.active_sources.get(source_id)
            if entry and entry['session_id'] == session_id:
                self.open_recording(entry)
            else:
                self.pending_live = None
                if self.library_review.currentWidget() is self.review_panel:
                    message = '录制已结束，可在历史记录中查看保存的录像'
                    self.review_state.setText(message)
                    self.report(message)
            return
        if self.live_source is None or self.current is None:
            return
        try:
            info = self.service.live_recording(*self.live_source)
        except RuntimeError:
            info = None
        if info is None or info['path'] != self.current['path']:
            # Stop/rotation closes an archive. Pick up its final short segment
            # without silently switching the user's selection to a new archive.
            metadata = Path(self.current['path']).with_name('recording.json')
            next_archive = info is not None
            if metadata.is_file():
                import json
                info = json.loads(metadata.read_text(encoding='utf-8'))
                recover_recorded_markers(info)
            elif not next_archive:
                return
            self.live_source = None
            self.live_button.hide()
            self.review_state.setText('本段录制已保存' if next_archive else '录制已结束 · 本地录像')
            self.review_assets.select('archive', self.current['path'])
            if next_archive:
                self.report('本段录制已保存。可从录像库打开正在录制的新分段。')
        if info is not None and info['path'] == self.current['path']:
            updated_range = info['duration'] > self.timeline.duration or bool(info.get('ended_at'))
            if updated_range:
                self.current.update(info)
            elif 'recorded_markers' in info:
                self.current['recorded_markers'] = info['recorded_markers']
            new_markers = import_recorded_markers(self.current)
            if info.get('recorded_markers'):
                self.refresh_markers()
                self.sync_home_review()
            if updated_range:
                for spin in (self.inpoint, self.outpoint):
                    spin.setMaximum(info['duration'])
                self.timeline.segments = info.get('segments', [])
                self.timeline.set_duration(info['duration'])
                self.refresh_library()
            if updated_range or new_markers:
                self.hub.save()
        if self.live_source is None and self.library_review.currentWidget() is self.review_panel:
            self.review_audio.start(self.current)
        core = self.preview.core
        if self.current.get('index_format') == 'hls':
            # EVENT playlists grow inside the demuxer. Playback and seeking use
            # the same instance, rather than restarting it on every new range.
            self.loaded_duration = self.current['duration']
        elif core is not None and core.eof_reached and self.current['duration'] > self.loaded_duration + .05:
            self.reload_preview(self.preview.position(), bool(core.pause))

    def reload_preview(self, position, paused):
        muted = bool(self.preview.core.mute) if self.preview.core else True
        self.preview.load(self.current['path'])
        self.change_playback_rate()
        self.loaded_duration = self.current['duration']
        self.preview.core.mute = muted
        self.preview.core.pause = True
        self.resume_position = (position, paused)

    def seek_live_edge(self):
        if self.current:
            self.refresh_live()
            self.seek_position(max(0, self.current['duration'] - 1))

    def seek_position(self, position):
        self.chat_anchor = None
        if not self.current:
            return
        self.selection_playing = False
        position = max(0, min(self.current['duration'], position))
        if self.preview is self.full_preview:
            self.show_review_position(position)
        if self.current.get('index_format') != 'hls' and self.current['duration'] > self.loaded_duration + .05:
            self.guard(lambda: self.reload_preview(position, bool(self.preview.core.pause) if self.preview.core else False))
        else:
            self.guard(lambda: self.preview.seek(position))

    def skip_review(self, seconds):
        if self.current:
            target = max(0, min(self.current['duration'], self.timeline.position + seconds))
            if target != self.timeline.position:
                self.seek_position(target)

    def scan(self):
        def submit():
            options = self.service.options()
            if not options.get('directory') and not self.owner.hub.preferences.get('clip_recording', {}).get('directory'):
                self.report('尚未选择录制目录，请打开录制设置。')
                return
            directories = list(dict.fromkeys(filter(None, [options.get('directory'), self.owner.hub.preferences.get('clip_recording', {}).get('directory')])))
            from .recording_settings import scan_recording_directories
            self.hub.submit('扫描录制目录', 'scan', scan_recording_directories, directories)
        self.guard(submit)

    def refresh_library(self, *_, if_changed=False, after_job=False):
        if not hasattr(self, 'library'):
            return
        page = self.library_review.currentWidget()
        if page is self.home:
            self.refresh_home()
            if after_job:
                return
        self.refresh_review_materials()
        if if_changed and page is not self.listing:
            return
        kind = self.category.value()
        rows = [entry for entry in self.library_tools.sorted_entries()
                if entry['path'] not in self.active_paths and
                (media_kind(entry) != 'clip' if kind == 'archive' else media_kind(entry) == kind)]
        # Compare only the metadata used by the cards. HLS segments and chat can be large.
        fields = ('path', 'title', 'created_at', 'ended_at', 'duration', 'size', 'cover_path', 'avatar_path')
        signature = (kind, [(id(entry), media_kind(entry), *(entry.get(key) for key in fields),
                             dict(entry.get('room') or {})) for entry in rows])
        if if_changed and signature == getattr(self, '_library_signature', None):
            return
        scroll = self.library.verticalScrollBar().value()
        selected = self.library.currentItem()
        selected_path = selected.data(Qt.UserRole) if selected else ''
        selected_paths = {item.data(Qt.UserRole) for item in self.library.selectedItems()}
        self.library.blockSignals(True)
        self.library.clear()
        for entry in rows:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, entry['path'])
            self.library.addItem(item)
            self.fill_identity(self.library, item, entry)
            if entry['path'] == selected_path:
                from PySide6.QtCore import QItemSelectionModel
                self.library.setCurrentItem(item, QItemSelectionModel.NoUpdate)
            item.setSelected(entry['path'] in selected_paths)
        self.library.blockSignals(False)
        self.library.reflow()
        self.filter_library()
        self.library.doItemsLayout()
        self.library.verticalScrollBar().setValue(scroll)
        self._library_signature = signature

    def selected_entry(self):
        if self.library_tools.batch.isChecked():
            entries = self.library_tools.selected()
            return entries[0] if len(entries) == 1 else None
        item = self.library.currentItem()
        if item is None or item.isHidden() or not item.isSelected():
            self.report('请先选择一份录像。')
            return None
        return next((entry for entry in self.hub.entries if entry['path'] == item.data(Qt.UserRole)), None)

    def import_media(self):
        path, _ = QFileDialog.getOpenFileName(self, '导入本地录像', '', '视频 (*.mp4 *.mkv *.mov *.ts *.flv *.webm)')
        if path:
            self.import_media_path(path)

    def import_media_path(self, path, *, paused=False):
        self.load_entry({'path': str(Path(path).resolve()), 'title': Path(path).stem, 'created_at': time.time()},
                        paused=paused)

    def open_selected(self):
        entry = self.selected_entry()
        if entry:
            self.load_entry(entry)

    def load_entry(self, entry, *, start=0, home=False, paused=False):
        request = (entry['path'], start, home, paused)
        progress = '正在探测本地录像，完成后打开回看。'
        if self.pending_review and self.pending_entry and self.pending_entry[0] == entry['path']:
            if self.pending_entry[2] and not home:
                self.report(progress)
            self.pending_entry = request
            return
        if any(job.kind == 'library_delete' and job.state in ACTIVE for job in self.hub.jobs):
            self.report('请等待录像删除完成后再打开文件。')
            return
        self.pending_live = None
        self.pending_review = ''
        self.pending_entry = None
        if home:
            self.home.watch.placeholder.setText('正在读取录像…')
        sidecar = Path(entry['path']).with_suffix('.danmaku.json')
        if not entry.get('danmaku_path') and sidecar.is_file():
            entry['danmaku_path'] = str(sidecar)
        if entry.get('segments'):
            self.review(entry, start=start, home=home, paused=paused)
            return
        def submit():
            if not Path(entry['path']).is_file():
                raise FileNotFoundError('原录像已移动或删除，请重新导入')
            ffmpeg = self.service.options()['ffmpeg']

            def inspect(job):
                info = {**entry, **probe(job, ffmpeg, entry['path'], self.hub.root / 'work')}
                if entry.get('danmaku_path'):
                    reader = ChatReader()
                    reader.read(entry['danmaku_path'])
                    info['chat_burned'] = reader.video_burned or entry.get('chat_burned', False)
                if not entry.get('cover_path'):
                    info['cover_path'] = thumbnail(job, ffmpeg, entry['path'], self.hub.root / 'thumbnails')
                return info

            job = self.hub.submit('打开：' + entry['title'], 'import', inspect)
            self.pending_review = job.id
            self.pending_entry = request
            if not home:
                self.report(progress)
        self.guard(submit)
        if home and not self.pending_review:
            self.home.watch.placeholder.setText('无法读取录像')

    def finish_review_request(self, entry, kind):
        if kind == 'import' and self.pending_entry:
            _, start, home, paused = self.pending_entry
            self.review(entry, start=start, home=home, paused=paused)
        else:
            self.review(entry)
            if kind == 'snapshot':
                self.report('正在回看点击时已写完的分段。再次选择正在录制的素材可打开更新的分段。')

    def show_review_page(self, kind, identity):
        page = self.library_review.currentWidget()
        if page is not self.review_panel:
            self.review_origin = self.listing if page is self.listing else self.home
        from_library = self.review_origin is self.listing
        self.review_home_link.setVisible(from_library)
        self.review_home_separator.setVisible(from_library)
        self.review_back.setText('录像库' if from_library else '首页')
        self.tabs.setCurrentWidget(self.library_page)
        self.library_review.setCurrentWidget(self.review_panel)
        self.filters.hide()
        self.refresh_review_materials()
        self.review_assets.select(kind, identity)
        self.fit_review()

    def review(self, entry, *, live_source=None, start=0, home=False, paused=False):
        self.save_last_review()
        self.review_audio.reset()
        self.chat_anchor = None
        self.live_source = live_source
        self.pending_review = ''
        self.pending_entry = None
        self.pending_live = None
        self.resume_position = None
        self.current = None
        self.review_screen.set_paused(False)
        self.preview.stop()
        watch = self.home.watch
        if home:
            watch.entry = entry
        else:
            watch.set_active(False)
        self.preview = watch.preview if home else self.full_preview
        self.selection_playing = False
        self.review_title.setText(entry['title'])
        self.review_title.setToolTip(entry['path'])
        self.set_review_metadata(entry)
        mode = '录制中 · 时间轴持续增长' if live_source else media_type(entry)
        self.review_state.setText(mode + (' · 画面已含弹幕' if entry.get('chat_burned') else ''))
        self.live_button.setVisible(live_source is not None)
        self.filename.setText(Path(entry['path']).stem + '-clip-' + datetime.now().strftime('%H%M%S'))
        duration = entry['duration']
        for spin in (self.inpoint, self.outpoint):
            spin.setRange(0, duration)
        self.timeline.segments = entry.get('segments', [])
        self.timeline.set_duration(duration, reset=True)
        self.timeline.set_position(0)
        self.timeline.select_annotation()
        self.current = entry
        self.burn_chat.blockSignals(True)
        self.burn_chat.setEnabled(bool(entry.get('danmaku_path')) and not entry.get('chat_burned', False))
        self.burn_chat.setChecked(self.burn_chat.isEnabled() and entry.get('export_burn_chat', False))
        self.burn_chat.blockSignals(False)
        self.mode.setCurrentIndex(1 if entry.get('danmaku_path') or self.export_scope.currentData() == 'merge' else 0)
        self.encoding.set_value(entry.get('encoding'))
        restore_ranges(entry)
        self.refresh_ranges()
        self.export_scope_changed()
        self.mode_changed()
        self.preview.chat.set_events([])
        self.chat_model.events = []
        self.chat_model.filter()
        self.sync_chat_layers()
        self.filter_chat()
        self.review_source_changed.emit()
        self.review_chat_style_changed.emit(self.review_chat_style())
        if self.heat_future is not None:
            self.heat_future.cancel()
        self.heat_future = None
        self.heat_reader = HighlightReader()
        self.heat_signature = None
        self.heat_next_check = 0
        self.heat_results.clear()
        self.heat_results.hide()
        self.timeline.heat_points = []
        self.timeline.heat_threshold = 0
        self.heat_status.setText('正在读取弹幕热度…')
        self.refresh_highlights()
        self.loaded_duration = duration
        self.position_label.setText(clock(0) + ' / ' + clock(duration))
        self.refresh_markers()
        if home:
            watch.set_active(True)
        else:
            self.review_audio.start(entry, live=bool(live_source))
            self.review_folder.setEnabled(True)
            self.review_playback.setEnabled(True)
            self.review_layout.widget(1).setEnabled(True)
            self.inspector.setEnabled(True)
            self.show_review_page('live' if live_source else 'archive', live_source[0] if live_source else entry['path'])
            self.report('')
        self.preview.show()
        seeking_on_load = 0 < start < duration
        self.preview.start_paused = paused or seeking_on_load
        self.guard(lambda: self.preview.load(entry['path']))
        if self.preview.core and seeking_on_load:
            self.resume_position = (start, paused)
        self.change_playback_rate()
        if not home:
            self.reset_review_audio()
        if home:
            watch.set_active(self.preview.core is not None)
            if self.preview.core is None:
                watch.placeholder.setText('无法打开播放器')
            watch.draft = list(self.current['selection']) if self.current['selected_range'] >= 0 else [None, None]
            level = self.home_volume()
            if self.preview.core is not None:
                self.preview.core.volume = level
            watch.set_audio(True, level)
            self.sync_home_review()
            watch.update_position(start if seeking_on_load else 0, paused=paused or self.preview.core is None)

    def apply_range(self):
        if not self.current or self.current['selected_range'] < 0:
            return
        start, end = self.range_inputs()
        if end <= start:
            return
        index = self.current['selected_range']
        self.current['ranges'][index].update(start=start, end=end)
        self.range_list.blockSignals(True)
        self.range_list.item(index).setText(f'{index + 1}. {clock(start)} → {clock(end)}')
        self.range_list.blockSignals(False)
        self.select_range(index)

    def refresh_selection(self, *_):
        if not self.current or 'selection' not in self.current:
            return
        ranges = self.current['ranges']
        selected = self.current['selected_range']
        start, end = self.current['selection']
        draft = self.range_inputs()
        self.timeline.endpoints = tuple(value if index in self.review_endpoints else None
                                        for index, value in enumerate(draft))
        self.timeline.update()
        self.update_review_annotation_tools()
        valid_draft = draft[1] > draft[0]
        changed = tuple(round(value, 3) for value in (start, end)) != draft
        self.new_range_button.setEnabled(valid_draft)
        self.apply_range_button.setEnabled(selected >= 0 and valid_draft and changed)
        active = enabled_ranges(self.current)
        self.ranges_all.setChecked(bool(ranges) and len(active) == len(ranges))
        all_valid = bool(active) and all(0 <= item['start'] < item['end'] <= self.current['duration'] for item in active)
        total = sum(max(0, item['end'] - item['start']) for item in active)
        if changed:
            label = '端点待保存 · 可新建或应用' if valid_draft else '出点必须晚于入点'
        else:
            label = f'当前 {clock(start)} → {clock(end)}' if selected >= 0 else '请设置入点和出点'
        self.selection_label.setText(label)
        self.selection_label.setVisible(changed or selected < 0)
        self.range_summary.setText(f'已启用 {len(active)}/{len(ranges)} 段 · 合计 {total:.3f} 秒')
        self.range_summary.setVisible(bool(ranges))
        self.heat_results.sync_saved(ranges)
        self.remove_range_button.setEnabled(selected >= 0)
        self.move_range_up.setEnabled(selected > 0)
        self.move_range_down.setEnabled(0 <= selected < len(ranges) - 1)
        valid = selected >= 0 and end > start and not changed
        scope = self.export_scope.currentData()
        can_export = self.current['duration'] > 0
        self.export_button.setEnabled(can_export)
        self.cut_export.generate.setEnabled(can_export if scope == 'full' else valid_draft if scope == 'current' else all_valid)
        self.cut_export.summary.setText(f'{clock(draft[0])} → {clock(draft[1])}' if scope == 'current' and valid_draft
                                       else label if scope == 'current' else f'整段时长 {clock(self.current["duration"])}'
                                       if scope == 'full' else f'{len(active)} 段 · 合计 {clock(total)}')
        self.review_project.setEnabled(all_valid)
        self.selection_button.setEnabled(valid)

    def refresh_ranges(self):
        if not self.current:
            return
        ranges = self.current['ranges']
        selected = self.current['selected_range']
        self.range_list.blockSignals(True)
        self.range_list.clear()
        for index, item in enumerate(ranges):
            row = QListWidgetItem(f"{index + 1}. {clock(item['start'])} → {clock(item['end'])}")
            row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
            row.setCheckState(Qt.Checked if item.get('enabled', True) else Qt.Unchecked)
            self.range_list.addItem(row)
        self.range_list.setCurrentRow(selected)
        if ranges:
            row_height = self.range_list.sizeHintForRow(0)
            self.range_list.setFixedHeight(max(48, min(150, len(ranges) * row_height + 12)))
        self.range_list.blockSignals(False)
        self.range_list.setVisible(bool(ranges))
        self.range_empty.setVisible(not ranges)
        self.ranges_all.setVisible(bool(ranges))
        self.select_range(selected)

    def select_range(self, index):
        if not self.current:
            return
        ranges = self.current['ranges']
        index = index if 0 <= index < len(ranges) else -1
        self.current['selected_range'] = index
        self.range_list.blockSignals(True)
        self.range_list.setCurrentRow(index)
        self.range_list.blockSignals(False)
        item = ranges[index] if index >= 0 else {'start': 0, 'end': 0}
        start, end = item['start'], item['end']
        self.review_endpoints = {0, 1} if index >= 0 else set()
        self.set_range_inputs(start, end)
        self.current['selection'] = [start, end]
        self.timeline.ranges = ranges
        self.timeline.selected_range = index
        self.timeline.set_selection(start, end)
        if self.home.watch.ready and self.preview is self.home.watch.preview:
            self.home.watch.draft = [start, end] if index >= 0 else [None, None]
        self.refresh_selection()
        self.hub.save()

    def add_range(self, start=None, end=None):
        if not self.current or self.current['duration'] <= 0:
            return
        if start is None or isinstance(start, bool):
            start, end = self.range_inputs()
        start, end = max(0, float(start)), min(self.current['duration'], float(end))
        if end <= start:
            return
        ranges = self.current['ranges']
        ranges.append({'start': start, 'end': end, 'enabled': True})
        self.current['selected_range'] = len(ranges) - 1
        self.refresh_ranges()

    def review_input_changed(self, index):
        self.review_endpoints.add(index)
        self.refresh_selection()

    def set_review_point(self, index, stamp=None):
        if not self.current:
            return
        inputs = (self.inpoint, self.outpoint)
        value = self.preview.position() if stamp is None else stamp
        other = 1-index
        if stamp is not None and other in self.review_endpoints:
            bound = inputs[other].value()
            if (value >= bound if index == 0 else value <= bound):
                return
        self.review_endpoints.add(index)
        inputs[index].setValue(value)
        self.refresh_selection()
        if stamp is None:
            self.timeline.select_annotation(endpoint=index)
            self.report(f'已设{"入点" if index == 0 else "出点"} · {clock(inputs[index].value())}')

    def apply_review_drag(self):
        if self.apply_range_button.isEnabled():
            self.apply_range()

    def add_review_marker(self):
        self.add_marker(instant=True)

    def trigger_review_tool(self, control):
        if not isinstance(QApplication.focusWidget(), (QLineEdit, QAbstractSpinBox)):
            control.click()

    def update_review_annotation_tools(self):
        timeline = self.timeline
        timeline.selected_markers.intersection_update(range(len(timeline.markers)))
        timeline.selected_endpoints.intersection_update(self.review_endpoints)
        count = len(timeline.selected_markers) + len(timeline.selected_endpoints)
        self.review_clear.setEnabled(bool(count))
        self.review_clear.setToolTip(f'清除所选（{count} 项）' if count else '左键选择，Ctrl＋左键多选')
        self.review_clear_all.setEnabled(bool(timeline.markers or self.review_endpoints))

    def clear_review_annotations(self, *, all_items=False):
        if not self.current:
            return
        timeline = self.timeline
        markers = self.current.get('markers', [])
        mark_ids = set(range(len(markers))) if all_items else timeline.selected_markers
        endpoints = self.review_endpoints if all_items else timeline.selected_endpoints
        count = len(mark_ids) + len(endpoints)
        if not count:
            return
        if mark_ids:
            markers[:] = [marker for index, marker in enumerate(markers) if index not in mark_ids]
            self.refresh_markers()
        if endpoints:
            remaining = self.review_endpoints - endpoints
            values = tuple(spin.value() if i in remaining else 0
                           for i, spin in enumerate((self.inpoint, self.outpoint)))
            selected = self.current['selected_range']
            if selected >= 0:
                self.current['ranges'].pop(selected)
                self.current['selected_range'] = -1
                self.refresh_ranges()
            self.selection_playing = False
            self.review_endpoints = remaining
            self.set_range_inputs(*values)
        self.hub.save()
        timeline.select_annotation()
        self.refresh_selection()
        self.report(f'已清除 {count} 项')

    def remove_range(self):
        if self.current and self.current['selected_range'] >= 0:
            self.current['ranges'].pop(self.current['selected_range'])
            self.current['selected_range'] = min(self.current['selected_range'], len(self.current['ranges']) - 1)
            self.refresh_ranges()

    def move_range(self, direction):
        if not self.current:
            return
        index = self.current['selected_range']
        destination = index + direction
        ranges = self.current['ranges']
        if index >= 0 and 0 <= destination < len(ranges):
            ranges[index], ranges[destination] = ranges[destination], ranges[index]
            self.current['selected_range'] = destination
            self.refresh_ranges()

    def range_toggled(self, item):
        if self.current:
            self.current['ranges'][self.range_list.row(item)]['enabled'] = item.checkState() == Qt.Checked
            self.refresh_selection()
            self.hub.save()

    def toggle_all_ranges(self, checked):
        if self.current:
            with QSignalBlocker(self.range_list):
                for index, item in enumerate(self.current['ranges']):
                    item['enabled'] = checked
                    self.range_list.item(index).setCheckState(Qt.Checked if checked else Qt.Unchecked)
            self.refresh_selection()
            self.hub.save()

    def export_scope_changed(self, *_):
        precise = self.export_scope.currentData() == 'merge' or self.burn_chat.isChecked()
        self.mode.model().item(0).setEnabled(not precise)
        if precise:
            self.mode.setCurrentIndex(1)
        if self.current and 'ranges' in self.current:
            self.refresh_selection()

    def save_burn_options(self, *_):
        if self.current:
            self.current['export_burn_chat'] = self.burn_chat.isChecked()
            self.hub.save()
        self.export_scope_changed()
        self.mode_changed()

    def material_chat_option(self, key):
        return (self.current or {}).get(key, MATERIAL_CHAT_DEFAULTS[key])

    def set_material_chat_option(self, key, value):
        if self.current:
            self.current[key] = value
            self.sync_chat_layers()
            self.review_chat_style_changed.emit(self.review_chat_style())
            if key == 'danmaku_offset':
                self.heat_next_check = 0
                self.filter_chat()
            self.guard(self.hub.save)

    def set_review_chat_enabled(self, enabled):
        if self.current:
            self.current['chat_enabled'] = enabled
            self.sync_chat_layers()
            self.guard(self.hub.save)

    def filter_chat(self, *_):
        self.chat_model.filter(self.chat_search.text(), self.chat_kind.currentData(), self.material_chat_option('danmaku_offset'))
        if self.chat_anchor is not None:
            index = self.chat_model.index_for_event(self.chat_anchor)
            if index.isValid():
                self.chat_list.setCurrentIndex(index)
        self.chat_count.setText(f'共 {len(self.chat_model.events)} 条 · 显示 {self.chat_model.rowCount()} 条'
            if self.current and self.current.get('danmaku_path') else '没有弹幕记录；旧录像或原版单文件无法补回。')

    def seek_chat(self, index):
        event = index.data(Qt.UserRole)
        if event and self.current:
            self.seek_position(event['time'] + self.material_chat_option('danmaku_offset'))
            self.chat_anchor = event
            self.chat_list.setCurrentIndex(index)

    def follow_chat(self, position):
        core = self.preview.core
        if not self.hub.preferences.get('review_chat_follow', True) or core is None or core.seeking or self.resume_position is not None:
            return
        if self.chat_anchor is not None:
            target = max(0, min(self.current['duration'], self.chat_anchor['time'] + self.material_chat_option('danmaku_offset')))
            # Keep the clicked row while paused, including seeks to equal timestamps.
            if core.pause or position <= target + .12:
                return
            self.chat_anchor = None
        index = self.chat_model.index_at(position)
        if index.isValid() and index != self.chat_list.currentIndex():
            self.chat_list.setCurrentIndex(index)
            self.chat_list.scrollTo(index, QAbstractItemView.PositionAtCenter)

    def export_chat(self, extension):
        if not self.current or not self.current.get('danmaku_path'):
            self.report('这份录像没有弹幕记录。')
            return
        start, end = self.range_inputs() if self.chat_scope.currentData() == 'selection' else (0, self.current['duration'])
        if end <= start:
            self.report('请先选择有效的时间范围。')
            return
        target, _ = QFileDialog.getSaveFileName(self, '导出弹幕（使用新文件名）',
            str(Path(self.current['path']).with_suffix('.danmaku.json' if extension == 'json' else '.ass')), f'弹幕 (*.{extension})')
        if not target:
            return
        if Path(target).suffix.lower() != '.' + extension:
            target += '.' + extension
        def save():
            if Path(target).exists():
                raise FileExistsError('目标已存在，请使用新文件名')
            events = trim_events(self.chat_model.events, start, end, shift=self.material_chat_option('danmaku_offset'))
            if extension == 'json':
                write_json(target, events, video_burned=self.current.get('chat_burned', False))
            else:
                write_ass(target, events, font_size=self.material_chat_option('chat_size'),
                          opacity=self.material_chat_option('chat_opacity'))
            self.report('弹幕已导出：' + target)
        self.guard(save)

    def change_playback_rate(self, *_):
        if self.preview.core is not None:
            self.preview.core.speed = self.playback_rate.rate()

    def mode_changed(self, *_):
        self.encoding.setEnabled(self.mode.currentData() == 'precise')
        if hasattr(self, 'burn_chat') and self.burn_chat.isChecked():
            self.mode_help.setText('将文字弹幕、表情与SC合成到MP4，另保留弹幕文件。沿用插件设置中的当前素材弹幕参数；重编码可能改变画质，变帧率录像按探测帧率输出。')
            return
        self.mode_help.setText('保留编码，输出 MKV。起止可能按关键帧扩展，成品时长可能超过选区；侧车弹幕按请求选区裁剪，可能与视频偏移，需同步时请选择精确切片。'
            if self.mode.currentData() == 'copy' else '输出 MP4，使用下方视频编码与AAC音频；需要更多时间，画质可能变化。')

    def save_encoding_options(self):
        if self.current:
            self.current['encoding'] = self.encoding.value()
            self.hub.save()

    def open_cut_export(self):
        if self.current:
            self.cut_export.title.setText(self.current['title'])
            self.refresh_selection()
            if self.cut_export.exec():
                self.export()

    def export(self):
        if not self.current:
            return
        mode = self.mode.currentData()
        scope = self.export_scope.currentData()
        start, end = (0, self.current['duration']) if scope == 'full' else self.range_inputs()
        burn = self.burn_chat.isChecked()
        encoding = self.encoding.value()
        suffix = '.mkv' if mode == 'copy' else '.mp4'
        name = Path(self.filename.text().strip() or 'clip').stem + suffix
        folder = Path(self.current['path']).parent
        if scope == 'separate':
            destination = QFileDialog.getExistingDirectory(self, '每个启用选区导出一个文件', str(folder))
            if not destination:
                return
            targets = [str(Path(destination) / f'{Path(name).stem}-{index + 1:03}{suffix}') for index, _ in enumerate(enabled_ranges(self.current))]
            def batch():
                job = self.hub.submit('批量导出：' + self.current['title'], 'export', export_ranges,
                    self.service.options()['ffmpeg'], dict(self.current), enabled_ranges(self.current), mode, targets, self.hub.root / 'work', False, burn, encoding)
                self.report('已提交后台任务：' + job.title)
            self.guard(batch)
            return
        target, _ = QFileDialog.getSaveFileName(self, '导出选区（使用新文件名）', str(folder / name), f'视频 (*{suffix})')
        if not target:
            return
        if Path(target).suffix.lower() != suffix:
            target += suffix
        def submit():
            if scope == 'merge':
                job = self.hub.submit('拼接导出：' + self.current['title'], 'export', export_ranges,
                    self.service.options()['ffmpeg'], dict(self.current), enabled_ranges(self.current), mode,
                    [target], self.hub.root / 'work', True, burn, encoding)
            else:
                job = self.hub.submit('导出：' + self.current['title'], 'export', export_clip,
                    self.service.options()['ffmpeg'], dict(self.current), start, end,
                    mode, target, self.hub.root / 'work', burn, encoding)
            self.report('已提交后台任务：' + job.title)
        self.guard(submit)

    def add_marker(self, *, instant=False):
        if not self.current:
            return
        home = self.preview is self.home.watch.preview
        position = min(self.current['duration'], self.home.watch.position if instant and home else self.preview.position())
        if instant:
            title, accepted = f"标记 {len(self.current.get('markers', [])) + 1}", True
        else:
            title, accepted = QInputDialog.getText(self, '添加素材标记', '标记说明')
        if accepted:
            self.current.setdefault('markers', []).append({'time': position, 'title': title.strip() or '标记'})
            self.hub.save()
            self.refresh_markers()
            self.sync_home_review()
            if instant and home and self.home.watch.ready:
                watch = self.home.watch
                watch.timeline.select_annotation(marker=len(self.current['markers']) - 1)
                watch.show_feedback(f'已添加标记 · {timecode(position, milliseconds=True)}')
            elif instant:
                self.timeline.select_annotation(marker=len(self.current['markers']) - 1)
                self.report(f'已添加标记 · {clock(position)}')

    def refresh_markers(self):
        self.timeline.markers = self.current.get('markers', []) if self.current else []
        self.timeline.update()

    def toggle_play(self):
        if self.preview.core:
            def toggle():
                core = self.preview.core
                core.pause = not core.pause
                if self.preview is self.full_preview:
                    self.review_screen.set_paused(core.pause)
            self.guard(toggle)

    def toggle_mute(self):
        if self.preview.core:
            muted = not self.preview.core.mute
            self.preview.core.mute = muted
            self.update_review_audio_icon(muted)

    def update_review_audio_icon(self, muted):
        self.mute_button.kind = 'speaker_muted' if muted else 'speaker'
        label = '开启声音' if muted else '静音'
        self.mute_button.setAccessibleName(label)
        self.mute_button.setToolTip(label)
        self.mute_button.update()

    def reset_review_audio(self):
        if self.full_preview.core is not None:
            self.full_preview.core.volume = self.review_volume.value()
        self.update_review_audio_icon(True)

    def set_review_volume(self, value):
        self.review_volume_value.setText(f'{value}%')
        if self.full_preview.core is not None:
            self.full_preview.core.volume = value
            self.full_preview.core.mute = False
            self.update_review_audio_icon(False)
        self.hub.preferences['review_volume'] = value
        self.review_preferences_timer.start()

    def set_review_sc(self, enabled):
        self.hub.preferences['review_sc_enabled'] = enabled
        self.sync_review_chat()
        self.review_sc_changed.emit(enabled)
        self.guard(self.hub.save)

    def set_review_chat_style(self, key, value):
        self.hub.preferences[key] = value
        self.sync_review_chat()
        self.review_chat_style_changed.emit(self.review_chat_style())
        self.review_preferences_timer.start()

    def reset_review_chat_style(self):
        for key in self.review_chat_style():
            self.hub.preferences.pop(key, None)
        self.sync_review_chat()
        self.review_chat_style_changed.emit(self.review_chat_style())
        self.guard(self.hub.save)

    def review_chat_style(self):
        prefs = self.hub.preferences
        values = {f'review_{key}': prefs.get(f'review_{key}') or self.material_chat_option(key)
                  for key in ('chat_size', 'chat_opacity', 'chat_speed')}
        values['review_chat_area'] = prefs.get('review_chat_area', 65)
        return values

    def sync_review_chat(self):
        if self.preview is self.full_preview and self.current:
            self.sync_chat_layers()

    def sync_chat_layers(self):
        has_chat = bool(self.current and self.current.get('danmaku_path') and not self.current.get('chat_burned'))
        enabled = has_chat and self.current.get('chat_enabled', True)
        renderer = self.preview.chat
        renderer.enabled = enabled
        prefs = self.hub.preferences
        full = self.preview is self.full_preview
        renderer.offset = self.material_chat_option('danmaku_offset')
        renderer.font_size = self.material_chat_option('chat_size')
        renderer.opacity = self.material_chat_option('chat_opacity')
        renderer.speed = self.material_chat_option('chat_speed')
        if full:
            style = self.review_chat_style()
            renderer.font_size = style['review_chat_size']
            renderer.speed = style['review_chat_speed']
            renderer.opacity = style['review_chat_opacity']
            renderer.area = style['review_chat_area'] / 100
            with QSignalBlocker(self.review_chat):
                self.review_chat.setChecked(enabled)
                self.review_chat.setEnabled(has_chat)
        if not enabled:
            renderer.clear()
        layer = self.preview.super_chats
        sc_key = 'review_sc_enabled' if full else 'home_sc_enabled'
        layer.enabled = enabled and prefs.get(sc_key, True)
        if not layer.enabled:
            layer.hide()

    def leave_review_audio(self, *_):
        page = self.library_review.currentWidget()
        if page not in (self.review_panel, self.cover_editor):
            self.review_audio.reset()

    def update_review_playhead(self, position):
        if (self.current and self.preview is self.full_preview and self.timeline.dragging != 'seek'
                and not (self.review_skip_back.isDown() or self.review_skip_forward.isDown())
                and self.timeline.position != position):
            self.show_review_position(position)

    def show_review_position(self, position):
        self.timeline.set_position(position)
        self.position_label.setText(clock(position) + ' / ' + clock(self.current['duration']))

    def tick_preview(self):
        if not self.isVisible() or not self.current:
            return
        if self.library_review.currentWidget() not in (self.review_panel, self.home):
            return
        if self.preview.starting_playback():
            return
        if self.library_review.currentWidget() is self.review_panel:
            self.review_audio.poll()
        self.refresh_highlights()
        try:
            if self.resume_position is not None and self.preview.core is not None and self.preview.core.time_pos is not None:
                position, paused = self.resume_position
                self.preview.seek(position)
                self.preview.core.pause = paused
                self.resume_position = None
            position = self.preview.position()
            end = self.current['selection'][1]
            if self.selection_playing and position >= end and self.preview.core:
                self.preview.core.pause = True
                self.preview.seek(end)
                self.selection_playing = False
            if self.preview is self.full_preview:
                self.follow_chat(position)
            if self.preview.chat_error:
                self.chat_count.setText('画面弹幕：' + self.preview.chat_error)
            if self.preview.core and self.preview is self.full_preview:
                paused = self.preview.core.pause
                self.review_screen.set_paused(paused)
                kind = 'play' if paused else 'pause'
                if self.play_button.kind != kind:
                    self.play_button.kind = kind
                    self.play_button.setAccessibleName('播放' if paused else '暂停')
                    self.play_button.setToolTip('播放' if paused else '暂停')
                    self.play_button.update()
            if self.preview is self.home.watch.preview and self.preview.core is not None:
                self.timeline.set_position(position)
                if self.resume_position is not None:
                    position = self.resume_position[0]
                if self.home.watch.timeline.dragging != 'seek':
                    self.home.watch.update_position(position, paused=self.preview.core.pause)
                self.sync_home_review()
        except Exception as error:
            self.report('播放器：' + str(error))

    def refresh_tasks(self):
        self.guard(self.finish_project_source)
        active = sum(job.state in ACTIVE for job in self.hub.jobs)
        self.task_button.setText(f'后台任务 ({active})' if active else '后台任务')
        self.review_tasks.setText(self.task_button.text())
        signature = [(job.id, job.state, job.progress, job.output, job.message) for job in self.hub.jobs]
        if signature == self.task_signature:
            return
        self.task_signature = signature
        scroll = self.tasks.verticalScrollBar().value()
        selected = self.tasks.currentItem()
        selected_id = selected.data(0, Qt.UserRole) if selected else ''
        self.tasks.clear()
        for job in reversed(self.hub.jobs):
            progress = f'{int(job.progress*100)}%' if job.kind == 'export' or job.state == 'done' else '—'
            item = QTreeWidgetItem([job.title, STATES.get(job.state, job.state), progress, job.output or job.message])
            item.setData(0, Qt.UserRole, job.id)
            results = job.result.get('outputs', [job.result]) if isinstance(job.result, dict) else []
            encoders = sorted({row['encoder'] for row in results if row.get('encoder')})
            item.setToolTip(3, job.message+('\n编码器：'+', '.join(encoders) if encoders else ''))
            self.tasks.addTopLevelItem(item)
            if job.id == selected_id:
                self.tasks.setCurrentItem(item)
        self.tasks.verticalScrollBar().setValue(scroll)
        self.sync_task_actions()

    def selected_job(self):
        selection = self.tasks.selectedItems()
        item = selection[0] if selection else None
        return next((job for job in self.hub.jobs if item and job.id == item.data(0, Qt.UserRole)), None)

    def sync_task_actions(self):
        job = self.selected_job()
        self.cancel_task_button.setEnabled(bool(job and job.state in ('queued', 'running')))
        self.open_result_button.setEnabled(bool(job and job.state == 'done' and job.output and Path(job.output).is_file()))

    def cancel_task(self):
        job = self.selected_job()
        if job and job.state in ('queued', 'running'):
            self.hub.cancel(job)

    def open_result(self):
        job = self.selected_job()
        if job and job.state == 'done' and job.output and Path(job.output).is_file():
            self.open_folder(job.output)

    def open_library_folder(self):
        entry = self.selected_entry()
        if entry:
            self.open_folder(entry['path'])

    @staticmethod
    def open_folder(path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    def closeEvent(self, event):
        self.review_audio.stop()
        from .home_settings import HomeSettings
        for dialog in self.findChildren(HomeSettings):
            if dialog.isVisible():
                dialog.reject()
        self.review_chat_popup.close()
        if self.review_layout.save_timer.isActive() or self.review_preferences_timer.isActive():
            self.review_layout.save_timer.stop()
            self.review_preferences_timer.stop()
            self.guard(self.hub.save)
        if self.home_volume_timer.isActive():
            self.home_volume_timer.stop()
            self.guard(self.hub.save)
        self.home_frame_timer.stop()
        self.cancel_pending_review()
        self.save_last_review()
        self.stop_home_review()
        self.library_tools.stop()
        if self.cover_editor is not None:
            self.cover_editor.shutdown()
        if self.project_editor is not None:
            self.project_editor.shutdown_preview()
        self.preview.stop()
        super().closeEvent(event)
        self.closed.emit()

    def showEvent(self, event):
        super().showEvent(event)
        self.library_tools.timer.start()
        self.library_tools.next_check = 0
        if getattr(self, 'cover_editor', None) is not None and self.library_review.currentWidget() is self.cover_editor:
            self.cover_editor.timer.start()
            return
        if getattr(self, 'project_editor', None) is not None and self.library_review.currentWidget() is self.project_editor:
            QTimer.singleShot(0, self.project_editor.request_preview)
        if self.current and self.library_review.currentWidget() is self.review_panel and self.preview.core is None:
            self.guard(lambda: self.preview.load(self.current['path']))
            self.change_playback_rate()
            self.reset_review_audio()
