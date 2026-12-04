"""Track source-only changing segmented glyphs with attributable speech and original crops."""

import hashlib
import re

import cv2
import numpy as np

PATTERNS = [
    {0, 1, 2, 3, 4, 5},
    {1, 2},
    {0, 1, 6, 4, 3},
    {0, 1, 6, 2, 3},
    {5, 6, 1, 2},
    {0, 5, 6, 2, 3},
    {0, 5, 6, 4, 2, 3},
    {0, 1, 2},
    {0, 1, 2, 3, 4, 5, 6},
    {0, 1, 2, 3, 5, 6},
]


def has_candidate(claims):
    return any(READING.search(c["text"]) for c in claims)


def observe(samples, claims, read_image):
    """Accept sequential source observations and reopen only a selected source crop."""
    if not has_candidate(claims):
        return []
    events = [(ms, layouts(frame), slot) for ms, frame, slot in samples]
    groups = []
    for _, frames in linked_observations(events, claims) + traces(events):
        context = witnesses(claims, frames)
        if not context:
            continue
        if len(groups) == 2:
            break
        if any(
            min(abs(f[0] - old["pts_ms"]) for f in frames for old in g["frames"]) < 5000
            or (
                g["start_ms"] < frames[-1][0]
                and frames[0][0] < g["end_ms"]
                and iou(g["frames"][0]["bbox"], frames[0][1]) > 0.28
            )
            for g in groups
        ):
            continue
        views = []
        previous = None
        for ms, box, _, _, slot, _ in frames:
            frame = read_image(slot)
            height, width = frame.shape[:2]
            x, y, w, h = map(int, box)
            left, top = max(0, x - h // 3), max(0, y - h // 3)
            right, bottom = min(width, x + w + h // 3), min(height, y + h + h // 3)
            crop = frame[top:bottom, left:right]
            gray = cv2.resize(
                cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (112, 48), interpolation=cv2.INTER_AREA
            ).astype(np.int16)
            bb = [left, top, right - left, bottom - top]
            if previous is not None:
                old_box, old_pixels = previous
                diff = np.abs(gray - old_pixels)
                if (
                    iou(old_box, bb) < 0.45
                    or (diff > 18).mean() < 0.004
                    or diff.mean() / 255 > 0.40
                ):
                    break
            previous = bb, gray
            ok, png = cv2.imencode(".png", crop)
            if not ok or slot["pts_ms"] != ms:
                raise ValueError("Source crop or display time changed")
            views.append(
                dict(
                    pts_ms=ms,
                    end_ms=slot["end_ms"],
                    frame_sha256=slot["frame_sha256"],
                    crop_sha256=hashlib.sha256(png.tobytes()).hexdigest(),
                    bbox=bb,
                )
            )
        if len(views) != len(frames):
            continue
        groups.append(
            dict(
                start_ms=views[0]["pts_ms"],
                end_ms=views[-1]["pts_ms"],
                frames=views,
                source_context=context,
            )
        )
    return groups


def glyph(mask):
    h, w = mask.shape
    if h < 7 or h > 75 or w < 3 or w / h > 1.1:
        return None
    if w / h < 0.31:
        return (1, 0.80) if mask.mean() > 0.43 else None
    norm = cv2.resize(mask.astype(np.float32), (12, 20), interpolation=cv2.INTER_AREA)
    cells = [
        (0, 4, 3, 9),
        (3, 9, 8, 12),
        (11, 17, 8, 12),
        (16, 20, 3, 9),
        (11, 17, 0, 4),
        (3, 9, 0, 4),
        (8, 12, 3, 9),
    ]
    values = np.array([norm[y:z, x:t].mean() for y, z, x, t in cells])
    results = []
    for d, segments in enumerate(PATTERNS):
        if d == 1:
            continue
        present = [values[j] for j in segments]
        absent = [values[j] for j in range(7) if j not in segments]
        strength = np.mean(present)
        gap = max(absent, default=0)
        if min(present) < 0.23 or strength < 0.48 or gap > 0.52:
            continue
        score = strength - 0.57 * gap
        results.append((float(score), d))
    if not results:
        return None
    score, d = max(results)
    return (d, score) if score > 0.41 else None


def direct_glyphs(frame, gray):
    """Seed the search from emissive or high-contrast strokes when a bezel is open or occluded."""
    H, W = gray.shape
    plane = frame.astype(np.int16)
    chroma = plane.max(2) - plane.min(2)
    masks = [
        ((chroma > 70) & (plane.max(2) > 135)).astype(np.uint8),
        (cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, np.ones((7, 7), np.uint8)) > 100).astype(
            np.uint8
        ),
        (cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, np.ones((7, 7), np.uint8)) > 95).astype(
            np.uint8
        ),
    ]
    modes = []
    for m in masks:
        _, _, stats, _ = cv2.connectedComponentsWithStats(m)
        found = []
        for x, y, w, h, area in stats[1:]:
            if not 0.026 * H < h < 0.20 * H or not 1 <= w <= h or area < 8:
                continue
            digit = glyph(m[y : y + h, x : x + w])
            if digit:
                found.append((int(x), int(y), int(w), int(h), *digit))
        for a in found:
            x, y, w, h, d, conf = a
            band = [
                v
                for v in found
                if x <= v[0] < x + 5.5 * h
                and abs(v[1] + v[3] / 2 - y - h / 2) < 0.20 * h
                and 0.65 * h < v[3] < 1.45 * h
            ]
            ordered = []
            for v in sorted(band):
                if ordered and v[0] - ordered[-1][0] - ordered[-1][2] > 0.64 * h:
                    break
                ordered.append(v)
            if not 2 <= len(ordered) <= 6 or not any(z[4] != 1 for z in ordered):
                continue
            end = max(z[0] + z[2] for z in ordered)
            # Preserve punctuation and leading signs at the native pixel scale.
            x0 = max(0, x - round(0.98 * h))
            x1 = min(W, end + round(0.45 * h))
            y0 = max(0, y - round(0.38 * h))
            y1 = min(H, max(z[1] + z[3] for z in ordered) + round(0.38 * h))
            area = plane[y0:y1, x0:x1]
            bg = np.median(area.reshape(-1, 3), axis=0)
            dist = np.abs(area - bg).max(2)
            if (dist < 52).mean() < 0.49:
                continue
            pts = np.vstack(
                [
                    np.argwhere(m[z[1] : z[1] + z[3], z[0] : z[0] + z[2]]) + [z[1], z[0]]
                    for z in ordered
                ]
            )
            ink_median = np.median(plane[pts[:, 0], pts[:, 1]], axis=0)
            if np.max(np.abs(ink_median - bg)) < 80:
                continue
            score = 0.2 * min(4, len(ordered)) + np.mean([z[5] for z in ordered])
            modes.append(
                (float(score), (x0, y0, x1 - x0, y1 - y0), "".join(str(z[4]) for z in ordered))
            )
    return modes


def appearance(frame, bb):
    x, y, w, h = bb
    H, W = frame.shape[:2]
    img = frame[max(0, y - h) : min(H, y + 2 * h), max(0, x - w // 3) : min(W, x + 4 * w // 3)]
    p = cv2.resize(img, (24, 18), interpolation=cv2.INTER_AREA).astype(np.float32)
    return np.vstack(
        [
            p[:4].reshape(-1, 3),
            p[-4:].reshape(-1, 3),
            p[4:-4, :4].reshape(-1, 3),
            p[4:-4, -4:].reshape(-1, 3),
        ]
    )


def layouts(frame):
    H, W = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    outline = cv2.Canny(gray, 32, 84)
    contours, _ = cv2.findContours(outline, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    modes = direct_glyphs(frame, gray)
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if not (0.06 * W <= w <= 0.53 * W and 0.033 * H <= h <= 0.24 * H and 1.65 <= w / h <= 9.0):
            continue
        if cv2.contourArea(c) < 0.62 * w * h:
            continue
        box = frame[y : y + h, x : x + w]
        pad = max(2, round(0.09 * h))
        core = box[pad:-pad, pad:-pad]
        if min(core.shape[:2]) < 8:
            continue
        pix = core.astype(np.int16)
        bins = pix // 32
        colors = bins[:, :, 0] * 64 + bins[:, :, 1] * 8 + bins[:, :, 2]
        modal = np.bincount(colors.ravel(), minlength=512).argmax()
        bg = np.median(pix[colors == modal], axis=0)
        contrast = np.abs(pix - bg).max(axis=2)
        if (contrast < 33).mean() < 0.48:
            continue
        best = None
        for thr in (72, 107, 147):
            mask = (contrast >= thr).astype(np.uint8)
            _, _, stats, _ = cv2.connectedComponentsWithStats(
                cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((2, 1), np.uint8))
            )
            found = []
            for xx, yy, ww, hh, area in stats[1:]:
                if xx == 0 or yy == 0 or xx + ww >= mask.shape[1] or yy + hh >= mask.shape[0]:
                    continue
                if hh < max(7, 0.30 * h) or ww > 1.1 * hh or area < 8:
                    continue
                digit = glyph(mask[yy : yy + hh, xx : xx + ww])
                if digit:
                    found.append((xx, yy, ww, hh, *digit))
            found.sort()
            for first in range(len(found)):
                band = [found[first]]
                for nxt in found[first + 1 :]:
                    prev = band[-1]
                    if (
                        nxt[0] - prev[0] - prev[2] > 0.8 * prev[3]
                        or abs(nxt[1] - prev[1]) > 0.34 * prev[3]
                    ):
                        break
                    if min(nxt[3], prev[3]) / max(nxt[3], prev[3]) < 0.62:
                        break
                    band.append(nxt)
                if len(band) < 2 or not any(g[4] != 1 for g in band):
                    continue
                score = min(4, len(band)) * 0.19 + float(np.mean([g[5] for g in band]))
                shape = "".join(str(g[4]) for g in band)
                if best is None or score > best[0]:
                    best = (score, shape)
        if best:
            modes.append((best[0], (x, y, w, h), best[1]))
    unique = []
    for row in sorted(modes, reverse=True):
        if all(iou(row[1], o[1]) < 0.42 for o in unique):
            unique.append(row)
    return [(*r, appearance(frame, r[1])) for r in unique[:8]]


def iou(a, b):
    x, y, w, h = a
    X, Y, W, H = b
    inter = max(0, min(x + w, X + W) - max(x, X)) * max(0, min(y + h, Y + H) - max(y, Y))
    return inter / max(1, w * h + W * H - inter)


def traces(events):
    tracks = []
    for t, detections, file in events:
        used = set()
        for strength, bb, pattern, signature in detections:
            hits = [
                (iou(bb, g[-1][1]), i)
                for i, g in enumerate(tracks)
                if i not in used
                and 0 < t - g[-1][0] <= 90000
                and iou(bb, g[0][1]) > 0.50
                and np.mean(np.abs(signature - g[0][5])) < 27
                and np.mean(np.abs(signature - g[-1][5])) < 24
            ]
            choice = max(hits, default=(0, -1))
            if choice[0] > 0.50:
                idx = choice[1]
                tracks[idx].append((t, bb, pattern, strength, file, signature))
            else:
                idx = len(tracks)
                tracks.append([(t, bb, pattern, strength, file, signature)])
            used.add(idx)
    result = []
    for track in tracks:
        streaks = []
        for row in track:
            if streaks and row[0] - streaks[-1][-1][0] < 4200 and row[2] == streaks[-1][-1][2]:
                streaks[-1].append(row)
            else:
                streaks.append([row])
        stable = [s for s in streaks if len(s) >= 2]
        if len(stable) < 2:
            continue
        a = stable[0]
        changed = [s for s in stable[1:] if s[-1][2] != a[-1][2]]
        if not changed:
            continue
        b = stable[-1]
        if b[-1][0] - a[0][0] < 3000 or b[-1][0] - a[0][0] > 240000:
            continue

        def choose(rows):
            return max(rows, key=lambda element: (element[3], element[0]))

        frames = [choose(a), choose(b)]
        if b[-1][2] == a[-1][2]:
            frames.insert(1, choose(changed[-1]))
        score = min(4, len(stable)) + 0.16 * min(15, len(track)) + 0.6 * min(q[3] for q in frames)
        result.append((score, frames))
    return sorted(result, key=lambda v: v[0], reverse=True)


READING = re.compile(
    r"\b(?:gauge|sensor|meter|[a-z]{2,}meter|dial|readout|(?:digital|analog|instrument|"
    r"numerical) (?:display|panel|readout)|reading (?:on|of|at)|reads? (?:about|around|"
    r"approximately|[-+]?\d))\b",
    re.I,
)
OBSERVING = re.compile(
    r"\b(?:watch|observe|observed|see|indicates?|shows?|measur(?:ed|ement)|read(?:ing|out|"
    r"s)?|changed?|went (?:up|down)|increase[sd]?|decrease[sd]?|how (?:much|many))\b",
    re.I,
)
EXCLUDE = re.compile(
    r"\b(?:off[- ](?:camera|screen)|do not|don't|never (?:read|watch)|different (?:device|"
    r"unit|sensor)|(?:queue|status|zone|error) code|serial number|clock|ticket|queue)\b",
    re.I,
)
MONITOR = re.compile(
    r"\b(?:watch|observe|keep (?:your |an? )?eye|pay attention|notice|look at|monitor|"
    r"read(?:ing|s)?)\b",
    re.I,
)


def witnesses(local_claims, frames):
    start = frames[0][0]
    end = frames[-1][0]
    span = [
        c for c in local_claims if c["end_ms"] >= start - 23000 and c["start_ms"] <= end + 18000
    ]
    anchors = [c for c in span if READING.search(c["text"])]
    second = [
        c
        for c in span
        if OBSERVING.search(c["text"]) and c not in anchors and abs(c["start_ms"] - end) < 22000
    ]
    if not anchors or not second or any(EXCLUDE.search(c["text"]) for c in span):
        return []
    selected = (
        min(anchors, key=lambda c: abs(c["start_ms"] - start)),
        min(second, key=lambda c: abs(c["start_ms"] - end)),
    )
    return [{k: c[k] for k in ("text", "start_ms", "end_ms")} for c in selected]


def linked_observations(events, claims):
    """Associate two separately narrated, visible readout observations with exact timestamps.

    No physical instrument identity or numerical change is asserted across view changes.
    """
    anchors = [c for c in claims if READING.search(c["text"]) and not EXCLUDE.search(c["text"])]
    sets = []
    for c in anchors:
        local = [
            (t, dd, f) for t, dd, f in events if c["start_ms"] - 2200 <= t <= c["end_ms"] + 15500
        ]
        views = []
        for i, (t, dd, f) in enumerate(local):
            if not i:
                continue
            prev_t, old, _ = local[i - 1]
            if t - prev_t > 2400:
                continue
            for strength, bb, pat, sig in dd:
                other = [
                    v
                    for v in old
                    if iou(bb, v[1]) > 0.65 and v[2] == pat and np.mean(np.abs(v[3] - sig)) < 22
                ]
                if other:
                    views.append((t, bb, pat, strength, f, sig))
        if views:
            sets.append((c, views))
    pairs = []
    for j, (c2, b) in enumerate(sets):
        if not MONITOR.search(c2["text"]):
            continue
        for c1, a in sets[:j]:
            gap = c2["start_ms"] - c1["end_ms"]
            if not 10000 <= gap <= 105000:
                continue
            for u in a:
                for v in b:
                    dt = v[0] - u[0]
                    if not 8000 < dt < 125000 or u[2] == v[2]:
                        continue
                    similarity = iou(u[1], v[1])
                    if similarity < 0.45:
                        continue
                    if not witnesses(claims, [u, v]):
                        continue
                    # Prefer late stable evidence after a question or request to look.
                    delay = max(0, v[0] - c2["end_ms"]) / 1000
                    confidence = (
                        min(u[3], v[3])
                        + similarity
                        + 0.10 * min(12, delay)
                        - 0.000025 * abs(u[0] - c1["end_ms"])
                    )
                    pairs.append((confidence, [u, v]))
    return sorted(pairs, key=lambda z: z[0], reverse=True)
