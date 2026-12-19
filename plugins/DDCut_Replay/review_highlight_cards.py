"""Selectable recommendations with a separate save action."""
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout

from ddm.ui import ElidedLabel

from .home_review import ReviewToolButton
from .timeline import timecode


class ReviewHighlightCard(QFrame):
    def __init__(self, peak, save):
        super().__init__(objectName='replayHighlightCard')
        self.peak = peak
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 5, 5, 5)
        row.setSpacing(5)
        text = QVBoxLayout()
        text.setSpacing(3)
        if peak.get('text'):
            caption = ElidedLabel(' '.join(peak['text'].split()))
            caption.setTextFormat(Qt.PlainText)
            caption.setToolTip(peak['text'])
            caption.setAttribute(Qt.WA_TransparentForMouseEvents)
            text.addWidget(caption)
        start, end = timecode(peak['start']), timecode(peak['end'])
        stamp = f'{start[3:]}–{end[3:]}' if start.startswith('00:') and end.startswith('00:') else f'{start}–{end}'
        metrics = f"{peak['count']} 条"
        if peak.get('sc_count'):
            metrics += f" · SC {peak['sc_count']} · ¥{peak['sc_amount']:g}"
        detail = ElidedLabel(f'{stamp} · {metrics}')
        detail.setObjectName('SettingsHint')
        detail.setToolTip(f"{stamp} · {metrics} · {peak.get('score', peak['count']):g} 分")
        detail.setAttribute(Qt.WA_TransparentForMouseEvents)
        text.addWidget(detail)
        row.addLayout(text, 1)
        self.save = ReviewToolButton('创建选区', 'plus')
        self.save.clicked.connect(lambda: save(peak))
        row.addWidget(self.save)

    def set_saved(self, saved):
        self.save.setEnabled(not saved)
        self.save.kind = 'range_saved' if saved else 'plus'
        title = '已保存选区' if saved else '一键创建选区'
        self.save.setAccessibleName(title)
        self.save.setToolTip(title)
        self.save.update()


class ReviewHighlightCards(QListWidget):
    selected = Signal(object)
    save_requested = Signal(object)

    def __init__(self):
        super().__init__(objectName='replayHighlightCards')
        self.setAccessibleName('亮点推荐')
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSpacing(3)
        self.itemClicked.connect(self.choose)
        self.itemActivated.connect(self.choose)
        self.itemSelectionChanged.connect(self.sync_selection)

    def choose(self, item):
        self.selected.emit(item.data(Qt.UserRole))

    def sync_selection(self):
        for i in range(self.count()):
            item = self.item(i)
            card = self.itemWidget(item)
            if card is not None and bool(card.property('selected')) != item.isSelected():
                card.setProperty('selected', item.isSelected())
                card.style().unpolish(card)
                card.style().polish(card)
                card.update()

    def replace(self, peaks, ranges):
        current = self.currentItem()
        selected = current.data(Qt.UserRole) if current else None
        self.clear()
        for peak in peaks:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 58))
            item.setData(Qt.UserRole, peak)
            item.setData(Qt.AccessibleTextRole, f"{timecode(peak['start'])} 至 {timecode(peak['end'])} {peak.get('text', '')}")
            self.addItem(item)
            self.setItemWidget(item, ReviewHighlightCard(peak, lambda value, item=item: self.save_item(item, value)))
            if selected and (selected['start'], selected['end']) == (peak['start'], peak['end']):
                self.setCurrentItem(item)
        self.sync_saved(ranges)

    def save_item(self, item, peak):
        self.setCurrentItem(item)
        self.save_requested.emit(peak)

    def sync_saved(self, ranges):
        saved = {(round(item['start'], 3), round(item['end'], 3)) for item in ranges}
        for i in range(self.count()):
            card = self.itemWidget(self.item(i))
            if card is not None:
                peak = card.peak
                card.set_saved((round(peak['start'], 3), round(peak['end'], 3)) in saved)
