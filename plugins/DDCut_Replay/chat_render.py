"""Deterministic replay lanes composited into one bitmap for libmpv."""
import ctypes
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication
from ddm import images, theme
from .chat_scene import ChatScene


CHAT_SPEEDS = (.5, .75, 1, 1.25, 1.5, 2)


class ReplayChat(QObject):
    imagesChanged = Signal()

    def __init__(self, preview, trace=None):
        super().__init__(preview)
        # Register the host's bundled chat font on the GUI thread before export workers start.
        theme.danmaku_font_family()
        self.preview = preview
        self.trace = trace
        self.events = []
        self.packets = []
        self.offset = 0
        self.font_size = 36
        self.opacity = 80
        self.speed = 1
        self.area = .65
        self.enabled = True
        self.images = {}
        self.loaders = {}
        self.canvas = QImage()
        self.layer_count = 0
        self.visible = set()
        self.signature = None
        self.frame = None

    def set_events(self, events):
        super_chats = getattr(self.preview, 'super_chats', None)
        if super_chats is None:
            self.events = events
        else:
            super_chats.set_events([event for event in events if event.get('kind') == 'super_chat'])
            self.events = [event for event in events if event.get('kind') != 'super_chat']
        self.signature = None
        self.frame = None

    def clear(self):
        core = self.preview.core
        if core is not None:
            for index in self.visible:
                core.overlay_remove(index)
        self.visible.clear()
        self.canvas = QImage()
        self.layer_count = 0
        self.scene = None
        self.signature = None
        self.frame = None

    def _loaded(self, url, pixmap):
        if not pixmap.isNull():
            self.images[url] = pixmap.toImage()
            self.signature = None
            self.frame = None
            self.imagesChanged.emit()

    def _ensure_image(self, url, event):
        if url in self.images or url in self.loaders:
            return
        path = (event.get('image_paths') or {}).get(url)
        picture = QImage(path) if path else None
        if picture is None or picture.isNull():
            cached = images.load_cached_emoticon(url)
            picture = cached.toImage() if cached is not None else None
        if picture is not None and not picture.isNull():
            self.images[url] = picture
            return
        if len(self.loaders) >= 16:
            return
        loader = images.AvatarLoader({url: url}, QApplication.instance(), subdir='emoticons')
        self.loaders[url] = loader
        loader.loaded.connect(self._loaded)
        loader.finished.connect(lambda: self.loaders.pop(url, None))
        loader.finished.connect(loader.deleteLater)
        QApplication.instance().aboutToQuit.connect(loader.wait)
        loader.start()

    def update(self, position):
        core = self.preview.core
        if core is None:
            return
        if not self.enabled or not self.events:
            if self.visible:
                self.clear()
            return
        dimensions = core.osd_dimensions or {}
        trace = self.trace
        if trace:
            trace.mark('libmpv.osd_dimensions')
        width, height = dimensions.get('w', 0), dimensions.get('h', 0)
        if not width or not height:
            return
        left, top = dimensions.get('ml', 0), dimensions.get('mt', 0)
        content_width = width - left - dimensions.get('mr', 0)
        content_height = height - top - dimensions.get('mb', 0)
        if content_width <= 0 or content_height <= 0:
            return
        signature = (content_width, content_height, self.font_size, self.opacity, self.speed, self.area)
        if signature != self.signature:
            self.scene = ChatScene(self.events, content_width, content_height,
                                   self.font_size, self.opacity, self.images, speed=self.speed, area=self.area)
            self.packets = self.scene.packets
            self.signature = signature
            if trace:
                trace.mark('ChatScene.build')
        media_time = position - self.offset
        frame = (round(media_time, 3), signature, left, top)
        if frame == self.frame:
            return
        layers = [(layer, x, y) for layer, x, y in self.scene.layers_at(media_time, self._ensure_image)
                  if x < content_width and x + layer.width() > 0 and y < content_height
                  and y + layer.height() > 0]
        self.layer_count = len(layers)
        if trace:
            trace.mark('ChatScene.layers_at')
        if layers:
            height = min(content_height, max(y + layer.height() for layer, _x, y in layers))
            if self.canvas.width() != content_width or self.canvas.height() < height:
                self.canvas = QImage(content_width, height, QImage.Format_ARGB32_Premultiplied)
            self.canvas.fill(0)
            painter = QPainter(self.canvas)
            for layer, x, y in layers:
                painter.drawImage(x, y, layer)
            painter.end()
            buffer = ctypes.c_ubyte.from_buffer(self.canvas.bits())
            if trace:
                trace.mark('ReplayChat.composite')
            core.overlay_add(0, left, top, '&' + str(ctypes.addressof(buffer)), 0, 'bgra',
                             content_width, height, self.canvas.bytesPerLine())
            self.visible = {0}
            if trace:
                trace.mark('libmpv.overlay_add')
        elif self.visible:
            core.overlay_remove(0)
            self.visible.clear()
        self.frame = frame
        if trace:
            trace.mark('ReplayChat.finish_frame')
