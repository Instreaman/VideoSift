"""Isolate a single equals sign and retain the expression to its right."""

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageOps


def whiten(im):
    a = np.asarray(im.convert("RGB"), dtype=np.float32)
    border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    bg = np.median(border, axis=0)
    delta = np.linalg.norm(a - bg, axis=2) / np.sqrt(3.0)
    low = max(5.0, float(np.percentile(np.linalg.norm(border - bg, axis=1) / np.sqrt(3.0), 50)))
    high = max(low + 18.0, float(np.percentile(delta, 99.5)))
    ink = np.uint8(np.clip((delta - low) * 255 / (high - low), 0, 255))
    otsu, _ = cv2.threshold(ink, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return 255 - ink, (ink >= max(52, min(155, otsu))).astype(np.uint8)


@dataclass(frozen=True)
class Bar:
    x: int
    y: int
    w: int
    h: int
    label: int


def bars(mask):
    h, w = mask.shape
    _, labels, base, _ = cv2.connectedComponentsWithStats(mask, 8)
    opened = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((1, 3), np.uint8))
    _, derived, st, _ = cv2.connectedComponentsWithStats(opened, 8)
    result = []
    for table, component in [(base, labels), (st, derived)]:
        for idx, (x, y, width, height, area) in enumerate(table[1:], 1):
            x, y, width, height, area = map(int, (x, y, width, height, area))
            if not (
                3 <= width <= max(6, 0.34 * w)
                and width >= 1.85 * height
                and height <= max(2, 0.34 * width)
                and area >= 0.56 * width * height
            ):
                continue
            ys, xs = np.nonzero(component[y : y + height, x : x + width] == idx)
            if len(xs) < 3:
                continue
            label = int(np.bincount(labels[ys + y, xs + x]).argmax())
            r = Bar(x, y, width, height, label)
            if r not in result:
                result.append(r)
    return result


def pairs(mask):
    h, w = mask.shape
    bs = bars(mask)
    found = []
    for a in bs:
        for b in bs:
            if b.y < a.y + a.h + 1 or a.label == b.label:
                continue
            large = max(a.w, b.w)
            small = min(a.w, b.w)
            gap = b.y - a.y - a.h
            if not (small / large >= 0.62 and gap <= max(3, 0.85 * large)):
                continue
            x0 = min(a.x, b.x)
            x1 = max(a.x + a.w, b.x + b.w)
            left = max(a.x, b.x)
            right = min(a.x + a.w, b.x + b.w)
            if (
                right - left < 0.66 * small
                or abs((a.x + a.w / 2) - (b.x + b.w / 2)) > 0.28 * large + 0.5
            ):
                continue
            if mask[a.y + a.h : b.y, left:right].mean() > 0.32:
                continue
            cy = (a.y + b.y + b.h) / 2
            top = max(0, int(cy - 2 * large))
            bot = min(h, int(cy + 2 * large) + 1)
            if (
                x0 < 2
                or w - x1 < max(4, small)
                or mask[top:bot, :x0].sum() < max(3, small)
                or mask[top:bot, x1:].sum() < max(4, small)
            ):
                continue
            # Reject runs cut from a much taller stroke, such as letters or table frames.
            score = (right - left) / large + small / large - 0.15 * abs(gap / large - 0.4)
            candidate = (x0, a.y, x1, b.y + b.h, float(score))
            found.append(candidate)
    clusters = []
    for cand in sorted(found, key=lambda c: -c[4]):
        x0, y0, x1, y1, _ = cand
        if any(
            abs(x0 + x1 - k[0] - k[2]) <= max(3, 0.36 * (x1 - x0))
            and abs(y0 + y1 - k[1] - k[3]) <= max(3, 0.54 * (y1 - y0))
            for k in clusters
        ):
            continue
        clusters.append(cand)
    return clusters


def crop(image):
    gray, mask = whiten(image)
    hits = pairs(mask)
    if len(hits) != 1:
        return None, dict(
            status="no_pair" if not hits else "ambiguous_pairs", pairs=[list(c[:4]) for c in hits]
        )
    x0, y0, x1, y1, _ = hits[0]
    h, w = mask.shape
    length = x1 - x0
    center = (y0 + y1) // 2
    # Keep indices, accents and fractions until a blank band separates rows.
    rows = mask[:, x1:].any(axis=1)
    blank = max(3, round(0.60 * length))
    lo, hi = 0, h
    for y in range(center - blank, -1, -1):
        if not rows[y : y + blank].any():
            lo = y + blank
            break
    for y in range(center + 1, h - blank + 1):
        if not rows[y : y + blank].any():
            hi = y
            break
    yy, xx = np.nonzero(mask[lo:hi, x1:])
    if len(xx) < max(4, length) or not len(set(xx)) >= 3:
        return None, dict(status="insufficient_rhs_ink", pairs=[[x0, y0, x1, y1]])
    roi = (x1, lo, min(w, x1 + int(xx.max()) + 3), hi)
    rhs = Image.fromarray(gray).crop(roi)
    rhs = ImageOps.expand(rhs, border=max(4, round(0.09 * min(rhs.size))), fill=255).convert("RGB")
    return rhs, dict(status="cropped", pairs=[[x0, y0, x1, y1]], crop_xyxy=list(roi))
