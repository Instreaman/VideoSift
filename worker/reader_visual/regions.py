"""Rank board regions by source pixels without using text or course identifiers."""

from dataclasses import dataclass

import cv2
import numpy as np

MAX_FRAME = 2
MAX_COURSE = 4


def foreground(frame):
    # Estimate the board/slide background by the most frequent quantized color.
    small = frame[::3, ::3].astype(np.int16)
    bins = (small[..., 0] // 32) * 64 + (small[..., 1] // 32) * 8 + small[..., 2] // 32
    winner = int(np.bincount(bins.ravel(), minlength=512).argmax())
    bg = np.median(small[bins == winner], axis=0)
    contrast = np.abs(frame.astype(np.int16) - bg).max(axis=2)
    if np.mean(contrast < 37) < 0.48:
        return None, None
    ink = (contrast >= 52).astype(np.uint8) * 255
    return ink, np.clip(255 - 1.45 * contrast, 0, 255).astype(np.uint8)


def iou(a, b):
    x, y, r, t = a
    u, v, s, z = b
    overlap = max(0, min(r, s) - max(x, u)) * max(0, min(t, z) - max(y, v))
    return overlap / max(1, (r - x) * (t - y) + (s - u) * (z - v) - overlap)


def proposals(frame):
    ink, norm = foreground(frame)
    if ink is None:
        return [], None
    H, W = ink.shape
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    glyphs = []
    strokes = []
    for X, Y, ww, hh, n in stats[1:]:
        x, y, w, h, num = map(int, (X, Y, ww, hh, n))
        if w >= W * 0.42 or h >= H * 0.23 or num < 2:
            continue
        glyphs.append((x, y, x + w, y + h))
        if 4 <= w <= W * 0.26 and h <= max(4, H * 0.014) and w >= 3 * h and num >= 0.62 * w * h:
            strokes.append((x, y, x + w, y + h))
    # Bound the nested geometry comparisons even on pixel-noise inputs.
    if len(strokes) > 256 or len(glyphs) > 4096:
        return [], norm
    seeds = []
    for x, y, r, t in strokes:
        w = r - x
        # Immediately above and below a rule require centered, substantial ink.
        cap = max(6, min(36, round(1.3 * w)))
        nearby = [
            g
            for g in glyphs
            if max(x - 2, g[0]) < min(r + 2, g[2])
            and g[3] - g[1] >= 3
            and g[2] - g[0] <= max(1.4 * w, 11)
        ]
        above = [
            g for g in nearby if 0 <= y - g[3] <= max(4, 0.55 * (g[3] - g[1])) and y - g[1] <= cap
        ]
        below = [
            g for g in nearby if 0 <= g[1] - t <= max(4, 0.55 * (g[3] - g[1])) and g[3] - t <= cap
        ]
        if above and below:
            parts = above + below
            if abs((min(g[0] for g in above) + max(g[2] for g in above)) / 2 - (x + r) / 2) <= max(
                4, 0.30 * w
            ) and abs(
                (min(g[0] for g in below) + max(g[2] for g in below)) / 2 - (x + r) / 2
            ) <= max(4, 0.30 * w):
                seeds.append(
                    ("stacked", (x, min(g[1] for g in parts), r, max(g[3] for g in parts)))
                )
        for sx, sy, sr, st in strokes:
            if not (
                t < sy <= t + max(5, 0.62 * w)
                and 0.65 * w <= sr - sx <= 1.45 * w
                and abs(x - sx) <= max(2, 0.2 * w)
            ):
                continue
            # Equals-like pairs require actual neighboring content on both sides.
            left = [
                g
                for g in glyphs
                if 0 <= x - g[2] <= max(16, 2.8 * w)
                and g[1] < st + 6
                and g[3] > y - 6
                and g[3] - g[1] >= 5
            ]
            right = [
                g
                for g in glyphs
                if 0 <= g[0] - r <= max(16, 2.8 * w)
                and g[1] < st + 6
                and g[3] > y - 6
                and g[3] - g[1] >= 5
            ]
            if left and right:
                seeds.append(("paired_horizontal", (min(x, sx), y, max(r, sr), st)))
    candidates = []
    for _kind, anchor in seeds:
        x, y, r, t = anchor
        center = (y + t) / 2
        height = max(t - y, 10)
        # Grow a single equation row horizontally, admitting numerator/denominator and indices.
        top = round(max(0, center - max(12, 1.15 * height)))
        bottom = round(min(H, center + max(12, 1.15 * height)))
        row = [g for g in glyphs if g[1] >= top and g[3] <= bottom and 1 < g[2] - g[0] <= W * 0.32]
        left, rr = x, r
        for _ in range(16):
            hits = [
                g
                for g in row
                if g[0] <= rr + max(10, 1.15 * height) and g[2] >= left - max(10, 1.15 * height)
            ]
            if not hits:
                break
            ll = min(left, min(g[0] for g in hits))
            rr2 = max(rr, max(g[2] for g in hits))
            if (ll, rr2) == (left, rr):
                break
            left, rr = ll, rr2
        parts = [g for g in row if left <= g[0] and g[2] <= rr]
        if not parts:
            continue
        bb = (
            max(0, left - 5),
            max(0, min(y, min(g[1] for g in parts)) - 4),
            min(W, rr + 5),
            min(H, max(t, max(g[3] for g in parts)) + 4),
        )
        if bb[2] - bb[0] < 14 or bb[3] - bb[1] < 13:
            continue
        anchors = [
            a
            for a in seeds
            if a[1][0] >= bb[0] and a[1][2] <= bb[2] and a[1][1] >= bb[1] and a[1][3] <= bb[3]
        ]
        counts = {
            k: len({a[1] for a in anchors if a[0] == k}) for k in ["stacked", "paired_horizontal"]
        }
        score = (
            3.2 * min(3, counts["stacked"])
            + 2.9 * min(2, counts["paired_horizontal"])
            + 0.1 * min(18, len(parts))
        )
        candidates.append((score, bb, counts))
    kept = []
    for entry in sorted(candidates, key=lambda v: (-v[0], v[1])):
        if all(iou(entry[1], v[1]) < 0.36 for v in kept):
            kept.append(entry)
        if len(kept) == MAX_FRAME:
            break
    return kept, norm


def fingerprint(crop):
    return cv2.resize(crop, (32, 12), interpolation=cv2.INTER_AREA)


@dataclass(frozen=True)
class Region:
    timestamp_us: int
    box: tuple[int, int, int, int]
    score: float
    fingerprint: np.ndarray


def select_regions(frames):
    """Select at most four source regions from the 5 s + 10 s grid."""
    candidates = []
    last = -1
    for index, (timestamp_us, frame) in enumerate(frames):
        grid = 5_000_000 + 10_000_000 * index
        if not grid <= timestamp_us < grid + 10_000_000 or timestamp_us <= last or index >= 8640:
            raise ValueError("Invalid board frame sequence")
        if frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != 3:
            raise ValueError("Expected BGR pixels")
        if not 0 < frame.shape[0] * frame.shape[1] <= 1920 * 1080:
            raise ValueError("Board frame dimensions exceed limit")
        last = timestamp_us
        rows, normalized = proposals(frame)
        for score, box, _ in rows:
            x, y, right, bottom = box
            key = fingerprint(normalized[y:bottom, x:right])
            candidates.append(Region(timestamp_us, box, score, key))
    selected = []
    for row in sorted(candidates, key=lambda r: (-r.score, r.timestamp_us, r.box)):
        if any(
            abs(row.timestamp_us - other.timestamp_us) < 40_000_000
            or np.abs(row.fingerprint.astype(float) - other.fingerprint).mean() < 7
            for other in selected
        ):
            continue
        selected.append(row)
        if len(selected) == MAX_COURSE:
            break
    return selected
