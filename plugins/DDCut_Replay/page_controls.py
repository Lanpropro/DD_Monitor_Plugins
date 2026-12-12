"""In-place navigation shared by the recording and editing surfaces."""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QPen
from ddm import theme
from ddm.sidebar_navigation import NavigationButton
from ddm.ui import ActionButton


class PageBack(NavigationButton):
    def _paint_icon(self, painter):
        painter.setPen(QPen(theme.qcolor(theme.TEXT2), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawLine(-7, 0, 7, 0)
        painter.drawLine(-7, 0, -1, -6)
        painter.drawLine(-7, 0, -1, 6)


def add_page_back(layout, callback, title='返回总览'):
    back = PageBack(title, 'undo')
    back.setFixedSize(28, 28)
    back.clicked.connect(callback)
    layout.addWidget(back)
    return back


class TaskButton(ActionButton):
    def __init__(self, home):
        super().__init__('后台任务' if home else '')
        self.setAccessibleName('后台任务')
        self.setToolTip('后台任务')
        self.setCheckable(True)
        self.setProperty('hasLabel', home)
        self.setObjectName('replayTaskButton')
        self.setFixedSize(92 if home else 30, 30)
        self.pending = 0

    def set_pending(self, count):
        if count != self.pending:
            self.pending = count
            self.setToolTip(f'后台任务 · {count} 项进行中' if count else '后台任务')
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(15, self.height() / 2)
        painter.setPen(QPen(theme.qcolor(theme.ACCENT if self.isChecked() else theme.TEXT2),
                            1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for y in (-4, 4):
            painter.drawLine(-7, y, -5, y + 2)
            painter.drawLine(-5, y + 2, -2, y - 2)
            painter.drawLine(1, y, 7, y)
        if self.pending:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor(theme.ACCENT))
            painter.drawEllipse(QRectF(6, -13, 6, 6))
        painter.end()


def add_page_actions(view, layout, *, home=False, section=''):
    task = TaskButton(home)
    view.task_buttons.append(task)
    task.clicked.connect(view.toggle_tasks)
    layout.addWidget(task)
    settings = NavigationButton('插件设置', 'settings')
    settings.setFixedSize(30, 30)
    settings.clicked.connect(lambda: view.open_plugin_settings(preview=section == 'preview',
                              shortcuts=section if section in ('editor', 'cover', 'projects') else '',
                              recording=section in ('library', 'inputs')))
    task.settings_button = settings
    layout.addWidget(settings)
    return task


def page_style():
    panel = theme.CONTENT if theme.is_light() else '#25292f'
    raised = theme.CONTENT_HOVER if theme.is_light() else '#333840'
    text = theme.TEXT1
    accent = theme.ACCENT if theme.is_light() else '#22bbee'
    return f'''
        #replayWorkspace #replayInspector, #replayWorkspace #replayLibrarySidebar,
        #replayWorkspace #replayTimelinePanel, #replayWorkspace #replayReviewPlayer,
        #replayWorkspace #replayPanel {{
            background:{panel}; border:1px solid {theme.BORDER}; border-radius:10px;
        }}
        #replayWorkspace #replayPanel QScrollArea, #replayWorkspace #replayPanel QScrollArea > QWidget > QWidget,
        #replayWorkspace #replaySelection, #replayWorkspace #replayReview QTabWidget::pane {{
            background:transparent; border:none;
        }}
        #replayWorkspace #ddInputs {{background:transparent;border:0;outline:none;}}
        #replayWorkspace #ddInputs::item {{height:48px; padding:0 8px;border:1px solid transparent;}}
        #replayWorkspace #ddInputs::item:selected {{background:{theme.ACCENT_SOFT};color:{text};}}
        #replayWorkspace #ddInputs QHeaderView::section {{background:transparent;border:none;padding:8px;color:{theme.TEXT3};}}
        #replayWorkspace #replayPageTitle {{font-size:22px;font-weight:650;color:{text};}}
        #replayWorkspace #replayPanelHeading, #replayWorkspace #replayInspector #SettingsTitle,
        #replayWorkspace #replayLibrarySidebar #SettingsTitle, #replayWorkspace #replayReviewPlayer #SettingsTitle {{
            font-size:15px; font-weight:600; color:{text};
        }}
        #replayWorkspace QPushButton#PrimaryButton {{
            border-radius:7px; min-height:22px;
        }}
        #replayWorkspace QPushButton#PrimaryButton:!disabled {{
            background:{accent};color:{'#ffffff' if theme.is_light() else '#05202b'};
            padding:5px 10px;border-radius:7px;font-weight:600;border:1px solid transparent;
        }}
        #replayWorkspace QPushButton#PrimaryButton:!disabled:hover {{background:{theme.ACCENT};}}
        #replayWorkspace #replayTaskButton {{
            padding:0; background:transparent;color:{theme.TEXT2};border:0;border-radius:6px;font-size:13px;
        }}
        #replayWorkspace #replayTaskButton[hasLabel="true"] {{padding-left:22px;}}
        #replayWorkspace #replayTaskButton:hover {{background:{raised};}}
        #replayWorkspace #replayTaskButton:checked {{background:{theme.ACCENT_SOFT};color:{theme.ACCENT};}}
        #replayWorkspace #replayTaskButton:focus {{border:1px solid {theme.ACCENT};}}
        #replayWorkspace QPushButton#IconButton[workflowAction="true"],
        #replayWorkspace #replayPanel QPushButton#IconButton,
        #replayWorkspace #replayInspector QPushButton#IconButton {{
            background:{raised}; border-radius:7px; border:1px solid transparent; min-height:22px; padding:5px 8px;
        }}
        #replayWorkspace #replayPanel QPushButton#IconButton:hover,
        #replayWorkspace #replayInspector QPushButton#IconButton:hover {{border-color:{theme.ACCENT};}}
    '''
