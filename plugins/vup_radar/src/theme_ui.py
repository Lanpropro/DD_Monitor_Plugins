"""Local CE appearance adapter. Each plugin ships its own copy."""
from pathlib import Path
from PySide6.QtCore import QObject, QEvent, QTimer, Qt
from PySide6.QtGui import QPalette, QIcon
from PySide6.QtWidgets import QApplication, QPushButton, QFrame, QLabel, QVBoxLayout
try:
    from ddm import theme as ce
except ImportError:
    ce = None


def is_light(host):
    try:
        light = getattr(ce, 'is_light', None)
        if callable(light):
            light = light()
        if isinstance(light, bool):
            return light
    except (RuntimeError, TypeError):
        pass
    mode = getattr(host, 'settings', {}).get('appearance_mode') if isinstance(getattr(host, 'settings', None), dict) else None
    if mode in ('light', 'dark'):
        return mode == 'light'
    if hasattr(host, 'property'):
        value = host.property('appearanceLight')
        if isinstance(value, bool):
            return value
    return QApplication.palette().color(QPalette.Window).lightness() > 127


class Watch(QObject):
    """Coalesce palette changes. No polling or application-wide style writes."""
    def __init__(self, widget, host, apply):
        super().__init__(widget)
        self.host, self.apply, self.last = host, apply, None
        self.defer = QTimer(self)
        self.defer.setSingleShot(True)
        self.defer.timeout.connect(self.refresh)
        widget.installEventFilter(self)
        if host is not widget and hasattr(host, 'installEventFilter'):
            host.installEventFilter(self)
        try:
            ce.signals().changed.connect(self.schedule)
        except (AttributeError, TypeError, RuntimeError):
            pass
        self.refresh()

    def schedule(self, *_):
        if not self.defer.isActive():
            self.defer.start(0)

    def eventFilter(self, obj, event):
        t = event.type()
        if t in (QEvent.Show, QEvent.PaletteChange, QEvent.ApplicationPaletteChange, QEvent.ThemeChange, QEvent.StyleChange):
            self.schedule()
        elif t == QEvent.DynamicPropertyChange and event.propertyName() == b'appearanceLight':
            self.schedule()
        return False

    def refresh(self):
        light = is_light(self.host)
        if light != self.last:
            self.last = light
            self.apply(light)


def bind_icon(button, host, factory):
    button.theme_watch = Watch(button, host, lambda light: button.setIcon(factory(light)))


def bind_panel(panel, host, accent, factory, changed=None):
    for button in panel.findChildren(QPushButton):
        button.setCursor(Qt.PointingHandCursor)
    def apply(light):
        panel.light_mode = light
        panel.setWindowIcon(factory(light))
        if light:
            bg, base, alt, border = '#f5f7fb', '#ffffff', '#f3f6fb', '#ccd4e0'
            text, muted, dim = '#192435', '#52627a', '#778397'
            hover, pressed, selected, focus = '#edf2fa', '#dfe7f4', '#dbe9ff', '#2362bc'
            warn, warn_bg = '#a02b3b', '#ffe7eb'
        else:
            bg, base, alt, border = '#181d26', '#222a36', '#27303e', '#414e62'
            text, muted, dim = '#f0f4fc', '#b0bdd1', '#8995a7'
            hover, pressed, selected, focus = '#344156', '#404d64', '#384e70', '#83c6ff'
            warn, warn_bg = '#ffabb2', '#502932'
        main, hot, down, ink = accent[0 if light else 1]
        folder = (Path(__file__).resolve().parents[1]/'assets').as_posix().replace('"', '\\"')
        panel.setStyleSheet(f"""
            QDialog {{background-color:{bg}; color:{text};}}
            QLabel, QCheckBox {{color:{text}; background:transparent;}}
            QLabel[role="heading"] {{font-size:23px; font-weight:700; color:{main};}}
            QFrame#RadarPreferences {{background:{base}; border:1px solid {border};border-radius:10px;}}
            QLabel[role="section"] {{font-weight:600;color:{text};}}
            QPushButton[role="disclosure"]:checked {{background:{selected};border-color:{focus};color:{text};}}
            QLabel[role="hint"] {{color:{muted};}}
            QCheckBox {{spacing:6px;}}
            QCheckBox::indicator, QTableView::indicator {{width:14px;height:14px; border:1px solid {muted};
                border-radius:4px; background:{base};}}
            QCheckBox::indicator:checked, QTableView::indicator:checked {{
                image:url("{folder}/tick.png");background:#2466ac; border-color:#2466ac;}}
            QCheckBox::indicator:hover {{border-color:{focus};}}
            QCheckBox::indicator:disabled {{border-color:{border};background:{alt};}}
            QCheckBox::indicator:disabled:checked {{background:#728196;}}
            QComboBox::drop-down {{border:none;width:20px;}}
            QAbstractSpinBox::up-button,QAbstractSpinBox::down-button {{width:18px;border:none;background:{alt};}}
            QAbstractSpinBox::up-button:hover,QAbstractSpinBox::down-button:hover {{background:{hover};}}
            QAbstractSpinBox::up-arrow {{image:url("{folder}/up.png");width:10px;height:6px;}}
            QComboBox::down-arrow,QAbstractSpinBox::down-arrow {{image:url("{folder}/down.png");width:10px;height:6px;}}
            QScrollBar:horizontal {{height:11px;background:{bg};}}
            QScrollBar:vertical {{width:11px;background:{bg};}}
            QScrollBar::handle {{background:{dim};border:2px solid {bg};border-radius:5px;min-height:24px;min-width:24px;}}
            QScrollBar::add-line,QScrollBar::sub-line {{height:0;width:0;}}
            QScrollBar::add-page,QScrollBar::sub-page {{background:transparent;}}
            QSlider::groove:horizontal {{height:5px;background:{border};border-radius:2px;}}
            QSlider::sub-page:horizontal {{background:{main};border-radius:2px;}}
            QSlider::handle:horizontal {{background:{main};width:15px;border-radius:7px;margin:-5px 0;}}
            QSlider::handle:horizontal:disabled,QSlider::sub-page:horizontal:disabled {{background:{dim};}}
            QTableView, QPlainTextEdit, QLineEdit, QComboBox, QAbstractSpinBox {{
                background-color:{base}; alternate-background-color:{alt}; color:{text};
                border:1px solid {border}; border-radius:6px;
                selection-background-color:{selected}; selection-color:{text};
            }}
            QLineEdit, QComboBox, QAbstractSpinBox {{padding:5px 8px; min-height:18px;}}
            QComboBox, QAbstractSpinBox {{padding-right:20px;}}
            QComboBox QAbstractItemView {{background-color:{base}; color:{text};
                selection-background-color:{selected}; selection-color:{text};}}
            QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{border-color:{focus};}}
            QAbstractSpinBox QLineEdit {{padding:0; min-height:0; background:transparent; border:none;}}
            QTableView {{gridline-color:{border};}}
            QHeaderView::section, QTableCornerButton::section {{background:{alt}; color:{muted};
                font-weight:600; padding:6px; border:none; border-bottom:1px solid {border};}}
            QPlainTextEdit {{padding:6px;}}
            QProgressBar {{background:{base}; color:{text}; text-align:center;
                border:1px solid {border}; border-radius:5px;}}
            QProgressBar::chunk {{background:{selected};border-radius:4px;}}
            QPushButton {{background:{base}; color:{text}; border:1px solid {border};
                border-radius:7px; padding:6px 11px; font-weight:600; min-height:18px;}}
            QPushButton:hover {{background:{hover};}}
            QPushButton:pressed {{background:{pressed};}}
            QPushButton[role="primary"] {{background:{main}; color:{ink}; border-color:{main};}}
            QPushButton[role="primary"]:hover {{background:{hot}; border-color:{hot};}}
            QPushButton[role="primary"]:pressed {{background:{down}; border-color:{down};}}
            QPushButton[role="danger"] {{color:{warn}; background:transparent; border-color:transparent;}}
            QPushButton[role="danger"]:hover {{background:{warn_bg}; border-color:{warn};}}
            QPushButton:focus, QPushButton[role]:focus {{border-color:{focus};}}
            QPushButton:disabled, QPushButton[role]:disabled {{color:{dim}; border-color:{border};background:{alt};}}
            QCheckBox:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {{color:{dim};}}
        """)
        if changed:
            changed(light, text, ink, warn)
    panel.theme_watch = Watch(panel, host, apply)


def section(text):
    label=QLabel(text)
    label.setProperty('role','section')
    return label


def preferences(header,title):
    panel=QFrame()
    panel.setObjectName('RadarPreferences')
    layout=QVBoxLayout(panel)
    layout.setContentsMargins(14,10,14,10)
    layout.setSpacing(10)
    button=QPushButton(title)
    arrows=[QIcon(str(Path(__file__).resolve().parents[1]/'assets'/(name+'.png'))) for name in ('down','up')]
    button.setIcon(arrows[0])
    button.setProperty('role','disclosure')
    button.setCheckable(True)
    button.setAutoDefault(False)
    button.toggled.connect(panel.setVisible)
    button.toggled.connect(lambda opened:button.setIcon(arrows[int(opened)]))
    header.addWidget(button)
    panel.hide()
    return button,panel,layout
