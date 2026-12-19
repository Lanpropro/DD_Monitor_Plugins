"""Small, source-versioned previews shared by the gallery and timeline workers."""
import hashlib
from pathlib import Path
import tempfile

from PySide6.QtGui import QImage


def cached_preview(work, path, slot, render, *, image=False):
    source = Path(path)
    try:
        info = source.stat()
    except OSError:
        return QImage() if image else b''
    identity = f'{source.absolute()}|{info.st_size}|{info.st_mtime_ns}|{slot}'
    name = hashlib.sha256(identity.encode('utf-8')).hexdigest()
    folder = Path(work) / 'project-previews'
    target = folder / (name + ('.png' if image else '.bmp'))
    try:
        payload = target.read_bytes()
        picture = QImage.fromData(payload)
        if not picture.isNull():
            return picture if image else payload
    except OSError:
        pass

    result = render()
    if result and (not image or not result.isNull()):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder) as scratch:
                temp = Path(scratch) / target.name
                if image:
                    if not result.save(str(temp)):
                        return result
                else:
                    temp.write_bytes(result)
                temp.replace(target)
            # Amortize pruning across writes without scanning the directory on every frame.
            if name.startswith('0'):
                files = [p for p in folder.iterdir() if p.suffix in ('.bmp', '.png')]
                if len(files) > 2048:
                    for old in sorted(files, key=lambda p: p.stat().st_mtime_ns)[:-1920]:
                        old.unlink(missing_ok=True)
        except OSError:
            pass  # A read-only or full cache must not prevent previewing the source.
    return result
