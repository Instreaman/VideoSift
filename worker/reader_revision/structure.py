"""Corroborating visual structure of an original board, independent of its text."""

import cv2
import numpy as np


def count_rows(ys, dist):
    starts = []
    for y in sorted(ys):
        if not starts or y - starts[-1] >= dist:
            starts.append(y)
    return len(starts)


def features(img):
    native_h, native_w = img.shape[:2]
    gray = cv2.resize(
        img, (480, max(120, round(480 * native_h / native_w))), interpolation=cv2.INTER_AREA
    )
    if len(gray.shape) == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)
    gray = gray[4:-4, 5:-5]
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (13, 13))
    lanes = []
    for operation in (cv2.MORPH_TOPHAT, cv2.MORPH_BLACKHAT):
        diff = cv2.morphologyEx(gray, operation, kernel)
        mask = (diff > min(68, max(17, float(np.percentile(diff, 92))))).astype(np.uint8)
        smooth = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((1, 3), np.uint8))
        lines = cv2.morphologyEx(smooth, cv2.MORPH_OPEN, np.ones((1, 6), np.uint8))
        _, _, stats, _ = cv2.connectedComponentsWithStats(lines)
        strokes = sorted(
            [
                (int(x), int(y), int(w), int(h))
                for x, y, w, h, a in stats[1:]
                if 6 <= w <= 70 and h <= 6 and w / h >= 2.3 and a / (w * h) > 0.58
            ],
            key=lambda v: v[1],
        )
        pairs = []
        for i, (x, y, w, h) in enumerate(strokes):
            for x2, y2, w2, _h2 in strokes[i + 1 :]:
                if y2 > y + 12:
                    break
                gap = y2 - y - h
                if not 1 <= gap <= 8 or max(w, w2) > 1.7 * min(w, w2):
                    continue
                overlap = min(x + w, x2 + w2) - max(x, x2)
                if overlap >= 0.65 * max(w, w2):
                    pairs.append(((x + w / 2 + x2 + w2 / 2) / 2, (y + h + y2) / 2))
                    break
        relation_rows = count_rows([y for _, y in pairs], 13)
        aligned = 0
        for center, _ in pairs:
            aligned = max(aligned, count_rows([y for x, y in pairs if abs(x - center) <= 12], 13))
        # Look for a horizontal connector with strokes approaching its endpoint from both sides.
        heads = []
        for x, y, w, h in strokes:
            if not 18 <= w <= 70:
                continue
            cy = y + h // 2
            if cy < 10 or cy + 10 >= mask.shape[0] or x + w < 11:
                continue
            end = x + w - 1
            scores = []
            for direction in (-1, 1):
                scores.append(
                    sum(
                        bool(
                            mask[
                                cy + direction * k - 1 : cy + direction * k + 2,
                                end - 2 * k : end - k + 1,
                            ].any()
                        )
                        for k in range(2, 7)
                    )
                )
            if min(scores) >= 4:
                heads.append((end, cy))
        arrow_rows = count_rows([y for _, y in heads], 13)
        value = (
            min(6, relation_rows) * 1.0
            + max(0, min(5, aligned) - 1) * 1.8
            + min(4, arrow_rows) * 0.65
        )
        lanes.append(
            dict(
                relation_like_rows=relation_rows,
                aligned_relation_rows=aligned,
                connector_like_rows=arrow_rows,
                structure_score=round(value, 2),
                polarity="bright" if operation == cv2.MORPH_TOPHAT else "dark",
            )
        )
    return max(lanes, key=lambda row: row["structure_score"])
