"""Select source-derived, corroborated board states inside each visual scene."""

from dataclasses import dataclass
from fractions import Fraction

import cv2
import numpy as np


@dataclass
class Candidate:
    t: Fraction
    slot: int
    layout: np.ndarray
    score: float


def inspect(board):
    mono = cv2.cvtColor(
        cv2.resize(board, (384, 240), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY
    )
    gray = mono[5:-6, 6:-6]
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 7))
    bright = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel)
    dark = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel)
    best = None
    for detail in (bright, dark):
        contrast = max(17, min(64, np.percentile(detail, 91)))
        _, labels, stats, centers = cv2.connectedComponentsWithStats(
            (detail > contrast).astype(np.uint8)
        )
        _, _, width, height, area = stats.T
        symbols = (
            (width >= 2)
            & (width <= 65)
            & (height >= 3)
            & (height <= 35)
            & (area >= 4)
            & (area <= 470)
            & (area <= width * height * 0.95)
        )
        symbols[0] = False
        count = int(symbols.sum())
        if count < 8:
            continue
        positions = centers[symbols]
        rows = len(set((positions[:, 1] // 17).astype(int)))
        columns = len(set((positions[:, 0] // 32).astype(int)))
        if rows < 2 or columns < 3:
            continue
        ink = symbols[labels]
        fraction = ink.mean()
        if not 0.002 < fraction < 0.29:
            continue
        layout = cv2.resize(ink.astype(np.float32), (48, 30), interpolation=cv2.INTER_AREA)
        contrast_score = float(np.percentile(detail[ink], 65))
        quality = (
            min(22.0, np.sqrt(count))
            * np.log1p(rows + columns)
            * (0.55 + min(105, contrast_score) / 105)
        )
        if best is None or quality > best[0]:
            best = float(quality), layout
    return best


def similarity(a, b):
    intersection = float(np.minimum(a, b).sum())
    return 2 * intersection / max(0.001, float(a.sum() + b.sum()))


def sample_scenes(records):
    """Break on cuts, persistent visual drift, or a gap in legible states."""
    result = []
    scene = []
    for row in records:
        split = scene and (
            not row
            or float(row.t - scene[-1].t) > 5.5
            or similarity(scene[-1].layout, row.layout) < 0.43
            or similarity(scene[0].layout, row.layout) < 0.28
        )
        if split:
            result.append(scene)
            scene = []
        if row:
            scene.append(row)
    if scene:
        result.append(scene)
    return result


def representatives(scene):
    # Short glimpses survive only if one neighbour substantiates the displayed layout.
    if len(scene) < 2:
        return []
    start = float(scene[0].t)
    windows = {}
    for i, row in enumerate(scene):
        left = scene[max(0, i - 1)]
        right = scene[min(len(scene) - 1, i + 1)]
        confirmation = (
            similarity(row.layout, left.layout) + similarity(row.layout, right.layout)
        ) / 2
        # Prefer a completed, sharp view while preserving early and intermediate transitions.
        local = row.score * (0.7 + 0.3 * confirmation)
        windows.setdefault(int((float(row.t) - start) / 12), []).append((row, local))
    retained = []
    for window in windows.values():
        peak = max(quality for _, quality in window)
        best = [row for row, quality in window if quality >= 0.94 * peak][-1]
        retained.append(best)
    return retained
