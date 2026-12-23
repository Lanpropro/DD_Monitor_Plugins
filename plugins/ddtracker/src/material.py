"""DD轨迹整页共用一张静态磨砂壁纸。浮动面板始终使用设置页纯色。"""
from PySide6.QtCore import Qt, QPoint, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from ddm import theme
from ddm.ui import SettingsSurface, continuous_path, frosted_pixmap, settings_color


class PageMaterial:
    def __init__(self):
        self.image = QPixmap()
        self.opacity = 100
        self.source_key = None

    @property
    def glass(self):
        return not self.image.isNull()

    def refresh(self, ctx, floating, reload=False):
        previous = self.opacity, self.source_key
        prefs = {} if floating else ctx.settings_presentation()
        enabled = isinstance(prefs, dict) and prefs.get("settings_glass_enabled")
        opacity = prefs.get("settings_glass_opacity", 70) if enabled else 100
        if opacity >= 100 or ctx.workspace_background_mask() >= 100:
            self.image = QPixmap()
            self.source_key = None
        elif reload or self.source_key is None:
            source = ctx.workspace_background_image()
            key = source.cacheKey()
            if key != self.source_key:
                self.source_key = key
                self.image = frosted_pixmap(QPixmap.fromImage(source), 32)
        self.opacity = opacity if self.glass else 100
        return previous != (self.opacity, self.source_key)


class Surface(SettingsSurface):
    def __init__(self, page, role="card"):
        super().__init__()
        self.material = page.material
        self.role = role
        self.setProperty("settingsSolid", True)

    def paintEvent(self, event):
        if not self.material.glass:
            if self.role != "header":
                super().paintEvent(event)
            return
        image = self.material.image
        window = self.window()
        offset = self.mapTo(window, QPoint())
        scale = max(window.width()/image.width(), window.height()/image.height())
        w, h = image.width()*scale, image.height()*scale
        dest = QRectF((window.width()-w)/2-offset.x(), (window.height()-h)/2-offset.y(), w, h)
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = continuous_path(rect, theme.RADIUS_LG)
        p.setClipPath(path)
        p.fillPath(path, QColor(settings_color("background")))
        p.drawPixmap(dest, image, QRectF(image.rect()))
        # 全页共用中性色罩层，弱化相邻卡片的明暗跳变。
        tint = QColor("#f3f6fc" if theme.is_light() else "#242a35")
        tint.setAlphaF(.42 + .58*self.material.opacity/100)
        p.fillPath(path, tint)
        p.setClipping(False)
        edge = QColor(35, 46, 72, 20) if theme.is_light() else QColor(255, 255, 255, 23)
        p.setPen(QPen(edge, .75))
        p.drawPath(path)
        p.end()
