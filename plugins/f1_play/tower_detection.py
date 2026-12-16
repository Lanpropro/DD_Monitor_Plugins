"""Locate two-column commentary telemetry and verify rank anchors offline."""
from collections import Counter
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

import cv2
import numpy as np


def locate_rows(frame):
    height, width = frame.shape[:2]
    # Badge detection runs at a common scale. OCR and final crops use original pixels.
    view = cv2.resize(frame, (1118, round(height * 1118 / width)), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(view, cv2.COLOR_BGR2HSV)
    color = (hsv[:, :, 1] > 60) & (hsv[:, :, 2] > 100)
    badges = badge_centers(color, (42, 55), (14, 21))
    counts = Counter(x for x, _ in badges)
    columns = sorted(x for x, count in counts.most_common(2) if count >= 3)
    colored = None
    if len(columns) == 2 and 280 <= columns[1] - columns[0] <= 490:
        centers = sorted(y for x, y in badges if x == columns[0])
        pitch = row_pitch(centers)
        if pitch is not None:
            colored = columns, centers, pitch, width / 1118, (0, -6, 20, 7)
    try:
        neutral = locate_neutral_rows(hsv[:, :, 2], width / 1118)
    except ValueError:
        if colored is None:
            raise
        return colored
    # A contiguous subset of colored badges can stop at the first grey row.
    # Favor the complete two-column grid when it recovers more rows.
    return neutral if colored is None or len(neutral[1]) > len(colored[1]) else colored


def badge_centers(visible, widths, heights):
    mask = cv2.morphologyEx(np.uint8(visible) * 255, cv2.MORPH_CLOSE, np.ones((3, 5), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = (cv2.boundingRect(contour) for contour in contours)
    return [(x, y + h / 2) for x, y, w, h in boxes if widths[0] <= w <= widths[1] and heights[0] <= h <= heights[1]]


def row_pitch(centers):
    if len(centers) < 5:
        return None
    steps = np.diff(centers)
    pitch = median(steps)
    return pitch if all(abs(step - pitch) < 2 for step in steps) else None


def locate_neutral_rows(value, scale):
    # Grey rank badges remain brighter than the dark row background. Require
    # the same complete row grid in both columns before asking OCR to confirm.
    badges = badge_centers(value > 65, (40, 58), (13, 24))
    columns = {}
    for x, _ in badges:
        nearby = [(left, y) for left, y in badges if abs(left - x) <= 3]
        centers = sorted(y for _, y in nearby)
        pitch = row_pitch(centers)
        if pitch is not None:
            columns[round(median(left for left, _ in nearby))] = (centers, pitch)
    for left, (centers, pitch) in sorted(columns.items()):
        for right, (other, _) in sorted(columns.items()):
            if (280 <= right - left <= 490 and len(centers) == len(other)
                    and all(abs(y - z) <= 2 for y, z in zip(centers, other))):
                return [left, right], centers, pitch, scale, (2, -6, 18, 6)
    raise ValueError('未定位到两列车手标签')


def field_image(frame, coords, scale, binary):
    x1, y1, x2, y2 = [round(v * scale) for v in coords]
    gray = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, (round((x2-x1)*40/(y2-y1)), 40), interpolation=cv2.INTER_CUBIC)
    # The timing tower uses both dark-on-light and light-on-dark labels.
    background = np.median(gray)
    contrast = np.abs(gray.astype(float) - background)
    ink = max(1, np.percentile(contrast, 96))
    gray = np.uint8(255 * (1 - np.clip(contrast / ink, 0, 1)))
    if binary:
        _, gray = cv2.threshold(gray, 0, 255, cv2.THRESH_OTSU)
    # Single digits often disappear when the Windows recognizer sees them
    # in isolation. Give its line detector a printed, value-independent prefix.
    line = np.full((76, gray.shape[1]+160), 255, np.uint8)
    line[18:58, 110:110+gray.shape[1]] = gray
    cv2.putText(line, 'READ', (14,49), cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2, cv2.LINE_AA)
    return line


def confirm_rows(frame, layout, engine):
    columns, centers, pitch, scale, rank_crop = layout
    left, top, right, bottom = rank_crop
    rows = []
    width = columns[1] - columns[0]
    with TemporaryDirectory() as directory:
        for x in columns:
            for y in centers:
                rect = [max(0, round((x-4)*scale)), max(0, round((y-pitch/2)*scale)),
                        round((width-1)*scale), round((y+pitch/2)*scale)-round((y-pitch/2)*scale)]
                row_index = len(rows)
                rows.append({'rect': rect})
                for binary in (False, True):
                    # Exclude the badge border and initials from the rank OCR.
                    img = field_image(frame, (x+left, y+top, x+right, y+bottom), scale, binary)
                    name = f'{2 * row_index + int(binary):04}.png'
                    cv2.imencode('.png', img)[1].tofile(Path(directory) / name)
        shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        readings = json.loads(subprocess.check_output(
            [str(shell), '-NoProfile', '-NonInteractive', '-File', str(engine),
             '-ImageDirectory', directory], encoding='utf-8', timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.PIPE))
    anchors = [0, 0]
    conflict = False
    pairs = zip(readings[::2], readings[1::2], strict=True)
    for index, pair in enumerate(pairs):
        # The vertical divider after the rank can be recognized as a pipe.
        first, second = (''.join(value.upper().split()).removeprefix('READ').rstrip('|') for value in pair)
        if first == second and re.fullmatch(r'[1-9][0-9]?', first):
            if int(first) == index + 1:
                anchors[index // len(centers)] += 1
            else:
                conflict = True
    confirmed = not conflict and min(anchors) >= 2
    return rows if confirmed else []
