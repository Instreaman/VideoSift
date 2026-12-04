"""Rank the most complete states of distinct visible source boards."""

import cv2
import numpy as np


def board(image):
    small = cv2.resize(image, (320, 180), interpolation=cv2.INTER_AREA)
    small = small[6:175, 4:316]
    col = small.astype(np.int16)
    quant = col // 32
    freq = quant[:, :, 0] * 64 + quant[:, :, 1] * 8 + quant[:, :, 2]
    bins = np.bincount(freq.ravel(), minlength=512)
    bg = np.median(col[freq == bins.argmax()], axis=0)
    difference = np.abs(col - bg).max(axis=2)
    if (difference < 36).mean() < 0.44:
        return None
    mask = (difference >= 50).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    x, y, w, h, area = stats.T
    chars = (area >= 3) & (area <= 530) & (w >= 2) & (h >= 3) & (w <= 78) & (h <= 34)
    chars[0] = False
    if chars.sum() < 9:
        return None
    centers = y[chars] + h[chars] / 2
    rows = len(set((centers // 16).astype(int)))
    if rows < 2:
        return None
    glyphs = chars[labels].astype(np.float32)
    layout = cv2.resize(glyphs, (52, 28), interpolation=cv2.INTER_AREA)
    return layout, float(np.sqrt(chars.sum()) * np.sqrt(rows)), bg


def overlap(a, b):
    return float(np.minimum(a, b).sum() / max(0.001, min(a.sum(), b.sum())))


def choose(records, max_frames):
    scenes, run = [], []

    def finish():
        if len(run) < 2:
            return
        peak = max(v[2] for v in run)
        best = [v for v in run if v[2] >= 0.91 * peak][-1]
        scenes.append(dict(row=best, begin=run[0][0], duration=run[-1][0] - run[0][0]))

    for row in records:
        if row is None:
            finish()
            run = []
            continue
        if run and (
            overlap(row[1], run[-1][1]) < 0.54
            or overlap(row[1], run[0][1]) < 0.34
            or np.max(np.abs(row[3] - run[0][3])) > 65
        ):
            finish()
            run = []
        run.append(row)
    finish()
    selected = []

    def rank(s):
        row = s["row"]
        visual_match = max((overlap(row[1], p["row"][1]) for p in selected), default=0)
        near = min((abs(row[0] - p["row"][0]) for p in selected), default=100000)
        return (
            (min(row[2], 32) + 2 * np.log1p(s["duration"] / 1000))
            * (1 - 0.6 * visual_match**2)
            * (0.60 + 0.40 * min(1, near / 35000))
        )

    while scenes and len(selected) < max_frames:
        top = max(scenes, key=rank)
        scenes = [s for s in scenes if s is not top]
        if any(
            overlap(top["row"][1], p["row"][1]) > 0.84 and abs(top["row"][0] - p["row"][0]) < 11000
            for p in selected
        ):
            continue
        selected.append(top)
    return selected
