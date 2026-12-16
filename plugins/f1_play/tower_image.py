"""Compose original commentary pixels off the GUI thread."""
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter


def prepare_image(image, manual, cached, inspect, sharpen, script):
    status = ''
    if cached and cached[2] != image.size():
        cached, inspect = None, True
    if inspect:
        try:
            import numpy as np
            from .tower_detection import confirm_rows, locate_rows
            rgb = image.convertToFormat(QImage.Format_BGR888)
            pixels = np.frombuffer(rgb.constBits(), np.uint8).reshape(rgb.height(), rgb.bytesPerLine())
            pixels = pixels[:, :rgb.width()*3].reshape(rgb.height(), rgb.width(), 3)
            layout = locate_rows(pixels)
            if cached is None or layout != cached[0]:
                rows = confirm_rows(pixels, layout, script)
                cached = (layout, [QRect(*row['rect']) for row in rows], image.size()) if rows else None
        except ValueError:
            cached = None
        except (ImportError, OSError, RuntimeError) as error:
            cached = None
            status = f'自动识别不可用，可手动框选（{type(error).__name__}）'
    bounds = image.rect()
    if manual is not None:
        bounds = QRect(round(manual.x()*image.width()), round(manual.y()*image.height()),
                       max(1, round(manual.width()*image.width())), max(1, round(manual.height()*image.height())))
        bounds = bounds.intersected(image.rect())
    rows = []
    for rect in cached[1] if cached else ():
        clipped = rect.intersected(bounds)
        if clipped.width() >= rect.width()*.95 and clipped.height() >= rect.height()*.75:
            rows.append(clipped)
    if not rows:
        empty = '选区内未识别到完整车手行' if manual is not None else '未确认遥测面板'
        return cached, QImage(), status or empty
    output = QImage(max(r.width() for r in rows), sum(r.height() for r in rows), QImage.Format_RGB32)
    output.fill(0)
    painter = QPainter(output)
    top = 0
    for rect in rows:
        painter.drawImage(0, top, image, rect.x(), rect.y(), rect.width(), rect.height())
        top += rect.height()
    painter.end()
    if sharpen:
        try:
            import numpy as np
            import cv2
            rgb = output.convertToFormat(QImage.Format_RGB888)
            buf = np.frombuffer(rgb.constBits(), np.uint8).reshape(rgb.height(), rgb.bytesPerLine())
            src = buf[:, :rgb.width()*3].reshape(rgb.height(), rgb.width(), 3)
            edge = cv2.Laplacian(src, cv2.CV_16S, borderType=cv2.BORDER_REPLICATE)
            adjusted = np.clip(src + np.clip(np.rint(-edge / 12), -10, 10), 0, 255).astype(np.uint8)
            output = QImage(adjusted.data, rgb.width(), rgb.height(), adjusted.strides[0], QImage.Format_RGB888).copy()
        except ImportError:
            status = '增强组件不可用，显示原画'
    return cached, output, status or f'{len(rows)} 行 · {"手动选区" if manual is not None else "自动识别"}'
