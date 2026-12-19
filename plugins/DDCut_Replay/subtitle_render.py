"""Caption frames shared by project previews and final export."""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QTextLayout, QTextOption
from ddm import theme
from .subtitles import caption_style, placed_cues


def _color(value, opacity):
    color = QColor(value)
    color.setAlphaF(opacity / 100)
    return color


class SubtitleGraphics:
    def __init__(self, project, width, height):
        self.cues = placed_cues(project)
        self.project = project
        self.width, self.height = width, height
        self.scale = height / 1080

    def _layout(self, content, style):
        font = QFont(style['font'] or theme.danmaku_font_family())
        font.setPixelSize(max(1, round(style['size']*self.scale)))
        font.setWeight(QFont.Weight(style['weight']))
        font.setItalic(style['italic'])
        font.setLetterSpacing(QFont.AbsoluteSpacing, style['spacing']*self.scale)
        metrics = QFontMetricsF(font)
        line_height = metrics.height()*1.12
        path = QPainterPath()
        y = 0.
        for paragraph in content.splitlines():
            layout = QTextLayout(paragraph or ' ', font)
            option = QTextOption()
            option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(option)
            # Qt line offsets are UTF-16 code units, including for non-BMP characters.
            encoded = paragraph.encode('utf-16-le')
            layout.beginLayout()
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(self.width*.9)
                start = line.textStart()*2
                text = encoded[start:start+line.textLength()*2].decode('utf-16-le')
                width = line.naturalTextWidth()
                left, baseline = (self.width-width)/2, y + metrics.ascent()
                path.addText(QPointF(left, baseline), font, text)
                if style['underline'] and text.strip():
                    path.addRect(left, baseline + metrics.underlinePos(), width, max(1., metrics.lineWidth()))
                y += line_height
            layout.endLayout()
        return path, y

    def _paint(self, painter, path, style, y, elapsed, remaining):
        painter.save()
        painter.translate(0, y)
        effect = style['animation']
        if effect != 'none':
            transition = min(style['animation_seconds'], (elapsed+remaining)/2)
            phase = min(1., elapsed/transition)
            if effect == 'fade':
                painter.setOpacity(min(phase, remaining/transition))
            elif effect == 'slide':
                painter.translate(0., 42*self.scale*(1-phase)**3)
                painter.setOpacity(phase)
            elif effect == 'pop':
                center = path.boundingRect().center()
                factor = 1 + .3*(1-phase)**2*(3.6*phase-1)
                painter.translate(center)
                painter.scale(factor, factor)
                painter.translate(-center)
        if style['background']:
            pad = max(2., 8*self.scale)
            painter.fillRect(path.boundingRect().adjusted(-pad, -pad/2, pad, pad/2),
                             _color(style['background_color'], style['background_opacity']))
        outline = style['outline']*self.scale if style['stroke'] else 0
        if style['shadow']:
            offset = max(1., 4*self.scale) + outline
            painter.fillPath(path.translated(offset, offset), _color(style['shadow_color'], style['shadow_opacity']))
        if outline:
            painter.strokePath(path, QPen(QColor(style['outline_color']), outline*2,
                                         Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        # Fill last so the inner half of the border cannot cover thin CJK strokes.
        if style['fill']:
            painter.fillPath(path, _color(style['color'], style['fill_opacity']))
        painter.restore()

    def frame_at(self, stamp):
        image = QImage(self.width, self.height, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        groups = {}
        for cue, start, end in self.cues:
            if start <= stamp < end and cue['text'].strip():
                style = caption_style(self.project, cue)
                path, height = self._layout(cue['text'], style)
                groups.setdefault(style['position'], []).append((path, height, style, stamp-start, end-stamp))
        if not groups:
            return image
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        try:
            for position, blocks in groups.items():
                height = sum(block[1] for block in blocks)
                margin = self.height*max(block[2]['margin'] for block in blocks)/100
                y = margin if position == 'top' else (self.height-height)/2 if position == 'middle' else self.height-margin-height
                for path, size, style, elapsed, remaining in blocks:
                    self._paint(painter, path, style, y, elapsed, remaining)
                    y += size
        finally:
            painter.end()
        return image
