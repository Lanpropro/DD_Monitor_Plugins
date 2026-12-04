"""Check F1's telemetry crop against original frames captured from the live side feed."""
import argparse
from pathlib import Path
import sys

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins'))
from f1_play.live_tower import ImageScroll
from f1_play.tower_image import prepare_image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ocr', type=Path, required=True)
    parser.add_argument('--tower', type=Path, nargs='+', required=True)
    parser.add_argument('--no-tower', type=Path, nargs='+', required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    app = QApplication([])
    for path in args.tower:
        frame = QImage(str(path))
        assert frame.width() == 1280 and frame.height() == 720, path
        cached, image, status = prepare_image(frame, None, None, True, False, args.ocr.resolve())
        assert cached and len(cached[1]) == 22 and not image.isNull(), (path, status)
        first = cached[1][0]
        assert image.pixel(15, 10) == frame.pixel(first.x() + 15, first.y() + 10), path
        print(f'{path.name}: {status}, {image.width()}x{image.height()} crop from 1280x720')
    for path in args.no_tower:
        frame = QImage(str(path))
        assert not frame.isNull(), path
        cached, output, _ = prepare_image(frame, None, None, True, False, args.ocr.resolve())
        assert cached is None and output.isNull(), path
    if args.output:
        assert image.save(str(args.output))
    scroll = ImageScroll()
    scroll.resize(320, 300)
    scroll.show()
    app.processEvents()
    scroll.display(image)
    app.processEvents()
    pixmap = scroll.label.pixmap()
    scale = scroll.devicePixelRatioF()
    assert pixmap.devicePixelRatio() == scale
    assert abs(pixmap.width() - round(scroll.viewport().width() * scale)) <= 1
    assert abs(scroll.label.width() - scroll.viewport().width()) <= 1
    print(f'telemetry display: {pixmap.width()}px at {scale}x')
    scroll.close()


if __name__ == '__main__':
    main()
