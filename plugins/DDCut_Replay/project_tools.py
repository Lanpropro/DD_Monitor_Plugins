"""Icon buttons for actions specific to the project editor."""
from PySide6.QtCore import QByteArray, QPoint, QRectF
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QSpacerItem

from ddm.dock_feedback import icon_color
from ddm.sidebar_navigation import NavigationButton
from .review_layout import ReviewPlaybackBar


class ProjectToolButton(NavigationButton):
    PATHS = {
        'undo': '<path d="M9 5 4 10l5 5M4 10h10a5 5 0 0 1 0 10h-2"/>',
        'redo': '<path d="m15 5 5 5-5 5m5-5H10a5 5 0 0 0 0 10h2"/>',
        'split': '<circle cx="6" cy="7" r="3"/><circle cx="6" cy="17" r="3"/>'
                 '<path d="m8 9 12 11M8 15 20 4"/>',
        'duplicate': '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M5 16H4V4h12v1"/>',
        'previous': '<path d="M4 5v14m4-7h12m-8-4-4 4 4 4"/>',
        'next': '<path d="M20 5v14m-4-7H4m8-4 4 4-4 4"/>',
        'snap': '<path d="M4 4h5v8a3 3 0 0 0 6 0V4h5v8a8 8 0 0 1-16 0Zm0 4h5m6 0h5"/>',
    }

    @classmethod
    def add(cls, row, label, icon, callback=None):
        control = cls(label, icon)
        if callback is not None:
            control.clicked.connect(callback)
        row.addWidget(control)
        return control

    def _paint_icon(self, painter):
        color = icon_color(self)
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="{color.name()}" stroke-opacity="{color.alphaF()}" stroke-width="1.7" '
               'stroke-linecap="round" stroke-linejoin="round">'
               + self.PATHS[self.kind] + '</svg>')
        QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(-9, -9, 18, 18))

class ProjectPlaybackBar(ReviewPlaybackBar):
    def group_controls(self, mute, rate):
        self.mute, self.rate = mute, rate
        self.balance = QSpacerItem(rate.width() - mute.width(), 0)
        self._grouped = False
        self.set_grouped(True)
        self.group_width = self.controls.sizeHint().width()

    def set_grouped(self, grouped):
        if grouped == self._grouped:
            return
        self._grouped = grouped
        if grouped:
            self.transport.insertWidget(0, self.mute)
            self.transport.insertSpacerItem(0, self.balance)
            self.transport.addWidget(self.rate)
        else:
            self.transport.removeItem(self.balance)
            self.audio_tools.addWidget(self.mute)
            self.rate_tools.addWidget(self.rate)
        self.mute.show()
        self.rate.show()

    def arrange(self):
        if hasattr(self, 'group_width'):
            screen_middle = self.picture.mapToGlobal(QPoint(self.picture.width() // 2, 0))
            center = self.mapFromGlobal(screen_middle).x()
            self.set_grouped(min(center, self.width() - center) >= (self.group_width + 1) // 2)
        super().arrange()
