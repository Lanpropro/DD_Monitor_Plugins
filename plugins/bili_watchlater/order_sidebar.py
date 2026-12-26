"""Virtualized large cards: one drag works both inside the queue and on wall tiles."""
from PySide6.QtCore import QMimeData, QPersistentModelIndex, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QCursor, QDrag, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QListView, QMenu,
                              QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget)
from ddm import motion, theme
from ddm.ui import BarIconButton
from .models import VOD_MIME, format_duration
from .card_presentation import avatar_thumbnail, draw_finished_icon
from .gallery_controls import relative_font
from .motion_trace import MotionTrace, measure
from .order_feedback import OrderFeedback
from .order_model import OrderModel
from .order_avoidance import OrderAvoidance
from .wheel_scroll import OrderWheelScroll
from .acceptance_trace import LiftTrace

ORDER_MIME = 'application/x-bili-watchlater-order'


class OrderDelegate(QStyledItemDelegate):
    title_flags = Qt.AlignTop | Qt.AlignLeft | Qt.TextWrapAnywhere

    def title_height(self, item):
        view = self.parent()
        width = max(1, view.viewport().width() - 8 - 48 - (40 if item.is_finished else 10))
        metrics = QFontMetrics(relative_font(view.font(), 1, bold=True))
        if metrics.horizontalAdvance(item.title) <= width:
            return 0
        return metrics.boundingRect(0, 0, width, 10000, self.title_flags, item.title).height()

    def sizeHint(self, option, index):
        # 按列表宽度计算，避免滚动条出现后行高变小，又立即隐藏滚动条。
        view = self.parent()
        height = max(100, round((view.width()-12)*9/16))
        if index.row() == view.feedback.expanded:
            height = max(height, self.title_height(index.data(Qt.UserRole)) + 2 * view.fontMetrics().height() + 30)
        return QSize(160, height + 12)

    def paint(self, painter, option, index):
        view = self.parent()
        item = index.data(Qt.UserRole)
        if item.bvid == view.dragged_bvid:
            return  # Keep the row's geometry, as the host's lifted follow card does.
        rect = QRectF(option.rect).adjusted(4, 4, -4, -8)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        painter.setClipPath(path)
        painter.fillRect(rect, theme.qcolor(theme.CONTENT))
        pixmap = view.page.covers.cached(item.cover_url)
        if pixmap is not None and not pixmap.isNull():
            source = QRectF(pixmap.rect())
            ratio = rect.width()/max(1,rect.height())
            if source.width()/source.height() > ratio:
                source.setWidth(source.height()*ratio)
            else:
                source.setHeight(source.width()/ratio)
            source.moveCenter(QRectF(pixmap.rect()).center())
            painter.drawPixmap(rect, pixmap, source)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        gradient.setColorAt(0, QColor(0,0,0,150))
        gradient.setColorAt(.6, QColor(0,0,0,25))
        gradient.setColorAt(1, QColor(0,0,0,180))
        painter.fillRect(rect, gradient)
        opacity = view.feedback.weights.get(index.row(), 0.)
        if opacity:
            painter.fillRect(rect, QColor(255,255,255,round(14*opacity)))
        if view.feedback.pressed == index.row():
            painter.fillRect(rect, QColor(0,0,0,32))
        expanded = view.feedback.expanded == index.row() and self.title_height(item) > 0
        if expanded:
            painter.fillRect(rect, QColor(0,0,0,95))
        avatar_rect = QRectF(rect.left()+10,rect.top()+10,30,30)
        painter.save()
        avatar_path = QPainterPath()
        avatar_path.addEllipse(avatar_rect)
        painter.setClipPath(avatar_path)
        painter.fillRect(avatar_rect, theme.qcolor(theme.ELEVATED))
        avatar = view.page.covers.cached(avatar_thumbnail(item.owner_face))
        if avatar is not None and not avatar.isNull():
            painter.drawPixmap(avatar_rect,avatar,QRectF(avatar.rect()))
        painter.restore()
        painter.setPen(QColor('white'))
        painter.setFont(relative_font(view.font(), 1, bold=True))
        title_right = 40 if item.is_finished else 10
        area = rect.adjusted(48,10,-title_right,-10)
        if expanded:
            painter.drawText(area, self.title_flags, item.title)
            owner_top = 14 + self.title_height(item)
        else:
            title = painter.fontMetrics().elidedText(item.title, Qt.ElideRight, int(area.width()))
            painter.drawText(area, Qt.AlignTop|Qt.AlignLeft, title)
            owner_top = 32
        painter.setFont(relative_font(view.font(), .88))
        owner = painter.fontMetrics().elidedText(item.owner_name, Qt.ElideRight, int(rect.width()-60))
        painter.drawText(rect.adjusted(48,owner_top,-10,-10), Qt.AlignTop|Qt.AlignLeft, owner)
        painter.drawText(rect.adjusted(10,10,-10,-10), Qt.AlignBottom|Qt.AlignLeft, str(index.row()+1))
        painter.drawText(rect.adjusted(10,10,-10,-10), Qt.AlignBottom|Qt.AlignRight, format_duration(item.duration))
        if item.is_finished:
            draw_finished_icon(painter,rect)
        painter.setClipping(False)
        if item.bvid in view.wall_bvids:
            accent = theme.qcolor(theme.ACCENT)
            accent.setAlphaF(.62)
            painter.setPen(QPen(accent, 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect,8,8)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor(theme.ACCENT))
            painter.drawRoundedRect(QRectF(0,rect.center().y()-12,3,24),1.5,1.5)
        if view.currentIndex() == index:
            painter.setPen(QPen(theme.qcolor(theme.ACCENT), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect,8,8)
        elif opacity:
            painter.setPen(QPen(QColor(255,255,255,round(115*opacity)),1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect,8,8)
        painter.restore()


class OrderList(QListView):
    reordered = Signal(str, object)
    chosen = Signal(object)
    items_replaced = Signal()
    removed_from_order = Signal(str)

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self.wall_bvids = set()
        self.setModel(OrderModel(self))
        self._pending_items = None
        self._press_pos = None
        self.dragged_bvid = None
        self._active_drag = None
        self._active_mime = None
        self.setFrameShape(QListView.NoFrame)
        self.setStyleSheet('QListView { background: transparent; border: 0; }')
        self.setItemDelegate(OrderDelegate(self))
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        # Match the host follow list's QScrollArea wheel step instead of item height.
        self.verticalScrollBar().setSingleStep(20)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.doubleClicked.connect(lambda row: self.chosen.emit(row.data(Qt.UserRole)))
        self.verticalScrollBar().valueChanged.connect(self.request_covers)
        self.cover_timer = QTimer(self)
        self._visible_image_urls = None
        self.cover_timer.setSingleShot(True)
        self.cover_timer.setInterval(80)
        self.cover_timer.timeout.connect(self.load_covers)
        self.drag_scroll = QTimer(self)
        self.drag_scroll.setInterval(30)
        self.drag_scroll.timeout.connect(self.scroll_drag)
        self.drag_y = 0
        page.covers.image_ready.connect(self.cover_ready)
        self.wheel_scroll = OrderWheelScroll(self)
        self.motion_trace = MotionTrace(page, areas=[self], visible=self.isVisible,
                                        parent=self, prefix='order timing')
        self.feedback = OrderFeedback(self)
        self.lift_trace = LiftTrace(self)
        self.avoidance = OrderAvoidance(self)
        self.drop_y = None
        self._menu_index = QPersistentModelIndex()
        self._item_menu = QMenu(self)
        self._item_menu.setToolTipsVisible(True)
        self._remove_from_account = self._item_menu.addAction('从稍后再看删除')
        self._remove_from_account.triggered.connect(self.remove_account_item)
        self._item_menu.addAction('从播放列表移除', self.remove_order_item)

    def set_on_wall(self, bvids):
        keys = set(bvids)
        changed = keys ^ self.wall_bvids
        if not changed:
            return
        self.wall_bvids = keys
        for row, item in enumerate(self.model().items):
            if item.bvid in changed:
                index = self.model().index(row, 0)
                self.model().dataChanged.emit(index, index, [Qt.AccessibleTextRole])
                self.viewport().update(self.visualRect(index))

    @measure('replace')
    def replace(self, items):
        if self.feedback.dragging:
            self._pending_items = list(items)
            return
        self.feedback.clear()
        current = self.currentIndex()
        selected = current.data(Qt.UserRole).bvid if current.isValid() else None
        value = self.verticalScrollBar().value()
        self.model().replace(items)
        for position, item in enumerate(self.model().items):
            if item.bvid == selected:
                self.setCurrentIndex(self.model().index(position,0))
                break
        self.verticalScrollBar().setValue(value)
        self.items_replaced.emit()
        self.request_covers()

    def mousePressEvent(self, event):
        self.wheel_scroll.cancel()
        if event.button() == Qt.LeftButton:
            self.lift_trace.press()
        self._press_pos = event.position().toPoint() if event.button() == Qt.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._press_pos = None
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        keyboard = event.reason() == QContextMenuEvent.Reason.Keyboard
        index = self.currentIndex() if keyboard else self.indexAt(event.pos())
        item = index.data(Qt.UserRole)
        if item is None or self.isRowHidden(index.row()):
            event.ignore()
            return
        self._menu_index = QPersistentModelIndex(index)
        self._remove_from_account.setVisible(not item.link_only)
        reason = self.page._remove_reason(item)
        self._remove_from_account.setEnabled(not item.link_only and not reason)
        self._remove_from_account.setToolTip(reason or '从 B 站账号的稍后再看删除')
        point = self.viewport().mapToGlobal(self.visualRect(index).center()) if keyboard else event.globalPos()
        self._item_menu.popup(point)
        event.accept()

    def remove_account_item(self):
        item = self._menu_index.data(Qt.UserRole)
        if item is not None:
            self.page._confirm_remove(item)

    def remove_order_item(self):
        item = self._menu_index.data(Qt.UserRole)
        if item is not None:
            self.removed_from_order.emit(item.bvid)

    def drag_mime(self, item):
        mime = QMimeData()
        mime.setData(VOD_MIME, item.bvid.encode('utf-8'))
        mime.setData(ORDER_MIME, item.bvid.encode('utf-8'))
        mime.setText(item.title)
        return mime

    def prepare_drag(self, index):
        item = index.data(Qt.UserRole)
        rect = self.visualRect(index)
        position = self._press_pos if self._press_pos is not None else rect.center()
        hotspot = position - rect.topLeft()
        hotspot = QPoint(max(0,min(hotspot.x(),rect.width()-1)),
                         max(0,min(hotspot.y(),rect.height()-1)))
        self.lift_trace.mark('geometry_ms')
        snapshot=self.viewport().grab(rect)
        self.lift_trace.mark('snapshot_ms')
        pixmap, hotspot = motion.lifted_drag(snapshot,hotspot)
        self.lift_trace.mark('lift_effect_ms')
        drag = QDrag(self)
        drag.setMimeData(self.drag_mime(item))
        drag.setPixmap(pixmap)
        drag.setHotSpot(hotspot)
        self.lift_trace.mark('mime_ms')
        return drag

    def startDrag(self, actions):
        index = self.currentIndex()
        if not index.isValid() or self.feedback.dragging:
            return
        self.lift_trace.begin()
        self.feedback.clear()
        self.lift_trace.mark('feedback_ms')
        drag = self.prepare_drag(index)
        self._active_drag, self._active_mime = drag, drag.mimeData()
        self.feedback.dragging = True
        source = index.data(Qt.UserRole).bvid
        start = getattr(self.page.context, 'start_sidebar_drag', None)
        if callable(start):
            try:
                started = start(self, self._active_mime, drag.pixmap(), drag.hotSpot(), QCursor.pos(),
                                on_finished=self.finish_drag)
                self.lift_trace.mark('host_start_ms')
                if started and self.feedback.dragging:
                    self.dragged_bvid = source
                    self.avoidance.begin(index.row())
                    self.lift_trace.mark('avoidance_ms')
                    self.viewport().repaint()
                    self.lift_trace.mark('gap_repaint_ms')
                elif self.feedback.dragging:
                    self.finish_drag()
            except BaseException:
                self.finish_drag()
                raise
            finally:
                self.lift_trace.end()
            return
        # Older hosts keep the existing native drag path.
        self.dragged_bvid = source
        self.avoidance.begin(index.row())
        try:
            self.viewport().repaint(self.visualRect(index))
            self.lift_trace.mark('gap_repaint_ms')
            self.lift_trace.end()
            drag.exec(Qt.CopyAction | Qt.MoveAction, Qt.CopyAction)
        finally:
            self.finish_drag()

    def finish_drag(self):
        drag, self._active_drag = self._active_drag, None
        self._active_mime = None
        self.drag_scroll.stop()
        self.set_drop_y(None)
        self.feedback.dragging = False
        self.avoidance.clear()
        self.dragged_bvid = None
        self._press_pos = None
        if drag is not None:
            drag.deleteLater()
        if self._pending_items is not None:
            items, self._pending_items = self._pending_items, None
            self.replace(items)
        self.feedback.sync_pointer()
        self.viewport().repaint()

    def owns_drag(self, event):
        return (self.feedback.dragging and event.mimeData() is self._active_mime) or event.source() is self

    def dragEnterEvent(self, event):
        if self.owns_drag(event) and event.mimeData().hasFormat(ORDER_MIME):
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)
        if event.isAccepted():
            self.drag_y = event.position().y()
            _index, y = self.insertion_at(event.position().toPoint())
            self.set_drop_y(y)
            self.drag_scroll.start()

    def scroll_drag(self):
        edge, height = 36, self.viewport().height()
        step = -12 if self.drag_y < edge else 12 if self.drag_y > height-edge else 0
        bar = self.verticalScrollBar()
        bar.setValue(bar.value()+step)
        _index, y = self.insertion_at(QPoint(2,round(self.drag_y)))
        self.set_drop_y(y)

    def dragLeaveEvent(self, event):
        self.drag_scroll.stop()
        self.set_drop_y(None)
        self.avoidance.reset_target()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.drag_scroll.stop()
        self.set_drop_y(None)
        if not self.owns_drag(event) or not event.mimeData().hasFormat(ORDER_MIME):
            event.ignore()
            return
        index, _y = self.insertion_at(event.position().toPoint())
        before = self.model().index(index,0).data(Qt.UserRole).bvid if index < self.model().rowCount() else None
        key = bytes(event.mimeData().data(ORDER_MIME)).decode('utf-8')
        self.reordered.emit(key, before)
        event.setDropAction(Qt.MoveAction)
        event.accept()

    def insertion_at(self, point):
        if self.avoidance.active:
            self.avoidance.hover(point)
            return self.avoidance.before_row(),self.avoidance.rect_for_slot(self.avoidance.gap).top()+2
        row = self.indexAt(point)
        if not row.isValid():
            return self.model().rowCount(), min(self.viewport().height()-2,point.y())
        rect = self.visualRect(row)
        after = point.y() > rect.center().y()
        return row.row() + int(after), rect.bottom()-2 if after else rect.top()+2

    def set_drop_y(self, y):
        for value in (self.drop_y,y):
            if value is not None:
                self.viewport().update(0,round(value)-5,self.viewport().width(),11)
        self.drop_y = y

    def request_covers(self, *_):
        self._visible_image_urls = None
        # 在已排定的时间读取最新视口，连续滚动不能一直推迟补图。
        if self.isVisible() and not self.cover_timer.isActive():
            self.cover_timer.start()

    @measure('load_covers')
    def load_covers(self):
        if not self.isVisible():
            return
        if self.page.covers._paused:
            self.page.covers.resume()
        for url in self.visible_urls():
            self.page.covers.get(url)

    @measure('visible_urls')
    def visible_urls(self):
        if not self.isVisible():
            return []
        covers, avatars = [], []
        rows = list(self.visible_items())
        for row in rows:
            item = row.data(Qt.UserRole)
            covers.append(item.cover_url)
            avatars.append(avatar_thumbnail(item.owner_face))
        urls = [url for url in covers+avatars if url]
        self._visible_image_urls = None if self.avoidance.active else set(urls)
        # 可见项优先。上下各预取两张卡，不为预取结果触发视口重绘。
        if rows and not self.avoidance.active:
            for edge, step in ((rows[-1].row(), 1), (rows[0].row(), -1)):
                for offset in (step, 2 * step):
                    row = self.model().index(edge + offset, 0)
                    if row.isValid() and not self.isRowHidden(row.row()):
                        item = row.data(Qt.UserRole)
                        urls.extend(url for url in (item.cover_url, avatar_thumbnail(item.owner_face)) if url)
        return urls

    def visible_items(self):
        if self.avoidance.active:
            for row in self.avoidance.preview:
                if row is not None and self.avoidance.rect_for_row(row).intersects(self.viewport().rect()):
                    yield self.model().index(row,0)
            return
        start = max(0,self.indexAt(QPoint(1,0)).row())
        for index in range(start,self.model().rowCount()):
            row = self.model().index(index,0)
            if self.isRowHidden(index):
                continue
            rect = self.visualRect(row)
            if rect.top() >= self.viewport().height():
                break
            if rect.bottom() >= 0:
                yield row

    @measure('image_callback')
    def cover_ready(self, url):
        if self.isVisible():
            # 画廊共用同一下载器。仅在侧栏可见范围变化后或拖动时重新检查。
            if (not self.avoidance.active and self._visible_image_urls is not None
                    and url not in self._visible_image_urls):
                return
            for row in self.visible_items():
                item = row.data(Qt.UserRole)
                if url in (item.cover_url, avatar_thumbnail(item.owner_face)):
                    self.viewport().update(self.visualRect(row))

    @measure('resize_layout')
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.doItemsLayout()
        self.request_covers()

    @measure('list_paint')
    def paintEvent(self, event):
        if self.avoidance.active:
            painter = QPainter(self.viewport())
            painter.setClipRegion(event.region())
            option = QStyleOptionViewItem()
            option.initFrom(self)
            for index in self.visible_items():
                option.rect = self.avoidance.rect_for_row(index.row())
                self.itemDelegate().paint(painter,option,index)
            painter.end()
        else:
            super().paintEvent(event)
        if self.drop_y is not None:
            painter = QPainter(self.viewport())
            painter.setPen(QPen(theme.qcolor(theme.ACCENT),2))
            painter.drawLine(6,round(self.drop_y),self.viewport().width()-6,round(self.drop_y))
            painter.end()

    def keyPressEvent(self, event):
        self.wheel_scroll.cancel()
        self.feedback.clear()
        super().keyPressEvent(event)

    def hideEvent(self, event):
        self.wheel_scroll.cancel()
        self.feedback.clear()
        self.motion_trace.timer.stop()
        self.set_drop_y(None)
        super().hideEvent(event)


class OrderSidebar(QWidget):
    order_changed = Signal()
    def __init__(self, page, order, play, parent=None):
        super().__init__(parent)
        self.page, self.order = page, order
        box = QVBoxLayout(self)
        box.setContentsMargins(0,0,0,0)
        header = QHBoxLayout()
        self.hint = QLabel(self)
        self.hint.setWordWrap(True)
        self.hint.setObjectName('SectionLabel')
        header.addWidget(self.hint, 1)
        self.sync_button = BarIconButton('恢复同步', 'sort', self)
        self.sync_button.set_icon_mode(True)
        self.sync_button.setObjectName('IconButton')
        self.sync_button.setAccessibleName('恢复同步')
        self.sync_button.setFixedSize(26, 26)
        self.sync_button.setToolTip('恢复同步，取消手动排序并跟随稍后再看页面的排序')
        self.sync_button.clicked.connect(self.follow_gallery)
        self.sync_button.hide()
        header.addWidget(self.sync_button)
        box.addLayout(header)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        self.list = OrderList(page, self)
        page.external_cover_urls = self.list.visible_urls
        def release_cover_source():
            if page.external_cover_urls == self.list.visible_urls:
                page.external_cover_urls = lambda: []
        self.destroyed.connect(release_cover_source)
        box.addWidget(self.list,1)
        self.list.chosen.connect(play)
        self.list.reordered.connect(self.reorder)
        self.list.removed_from_order.connect(self.remove)
        self.query = ''
        self.list.items_replaced.connect(lambda: self.set_filter(self.query))

    def refresh(self):
        self.hint.setText('手动排序' if self.order.manual else '双击播放 · 拖动排序或拖入格子')
        self.sync_button.setVisible(self.order.manual)
        items = self.order.snapshot()
        self.list.replace(items)
        empty = ('没有未看完的视频；可在设置中选择包含已看完内容。'
                 if not items and self.order.snapshot(include_finished=True) else
                 '播放列表为空。' if self.order.items else
                 '列表为空；打开稍后再看页面可刷新或登录。')
        self.status.setText('' if items else empty)
        self.status.setVisible(not items)

    def follow_gallery(self):
        if self.order.follow_gallery():
            self.refresh()
            self.order_changed.emit()

    def reorder(self, key, before):
        if self.order.move(key, before):
            self.refresh()
            self.order_changed.emit()

    def remove(self, key):
        if self.order.remove(key):
            self.refresh()
            self.order_changed.emit()

    def set_filter(self, text):
        self.list.wheel_scroll.cancel()
        self.query = str(text).strip().lower()
        for index in range(self.list.model().rowCount()):
            row = self.list.model().index(index,0)
            item = row.data(Qt.UserRole)
            self.list.setRowHidden(index,self.query not in f'{item.title} {item.owner_name} {item.bvid}'.lower())
        self.list.request_covers()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.page.refresh_from_wall()
        self.list.request_covers()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.list.cover_timer.stop()
        self.list.drag_scroll.stop()
        if not self.page._visible:
            self.page.covers.pause()


class DeferredOrderSidebar(QWidget):
    """Do not build the browser or start account requests during host startup."""
    def __init__(self, factory):
        super().__init__()
        self.factory = factory
        self.content = None
        self.query = ''
        QVBoxLayout(self).setContentsMargins(0,0,0,0)

    def showEvent(self, event):
        super().showEvent(event)
        if self.content is None:
            self.content = self.factory()
            if self.content is not None:
                self.layout().addWidget(self.content)
                self.content.set_filter(self.query)

    def set_filter(self, text):
        self.query = text
        if self.content is not None:
            self.content.set_filter(text)

    def request_refresh(self):
        if self.content is not None:
            self.content.page.refresh_from_wall()
