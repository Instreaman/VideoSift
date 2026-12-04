"""Select later readable board states using only original JPEGs supplied by Rust."""

from bisect import bisect_left
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np


class RequestFrames(Exception):
    """The parent may resume only after decoding these original frame intervals."""

    def __init__(self, spans):
        self.spans = [list(span) for span in spans]
        super().__init__("Original terminal frames are required")


def strokes(mask):
    h, w = mask.shape
    vertical = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((max(9, h // 28), 1), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(vertical)
    sticks = [
        (int(x), int(y), int(dx), int(dy))
        for x, y, dx, dy, area in stats[1:]
        if 3 <= x < w - 5
        and 2 <= y < h - 4
        and h * 0.045 <= dy <= h * 0.46
        and dx <= max(9, dy * 0.18)
        and area >= dy * 0.60
    ]
    outline = cv2.HoughLinesP(
        mask * 255,
        1,
        np.pi / 180,
        threshold=max(12, h // 22),
        minLineLength=max(12, h // 19),
        maxLineGap=max(2, h // 90),
    )
    for x1, y1, x2, y2 in [] if outline is None else outline.reshape(-1, 4):
        y, dy = min(y1, y2), abs(y1 - y2) + 1
        x, dx = min(x1, x2), abs(x1 - x2) + 1
        if 3 <= x <= w - 5 and 2 <= y <= h - 4 and dy <= h * 0.46 and dx <= max(4, dy * 0.14):
            new = tuple(map(int, (x, y, dx, dy)))
            if not any(
                abs(x - sx) <= 5 and abs(y - sy) <= 7 and abs(dy - sh) <= 7
                for sx, sy, _, sh in sticks
            ):
                sticks.append(new)
    candidates = []
    for x, y, dx, dy in sticks:
        for u, v, du, dv in sticks:
            width = u - x
            if not max(12, dy * 0.32) <= width <= min(0.89 * w, dy * 8):
                continue
            if min(dy, dv) < 0.58 * max(dy, dv) or abs(y - v) > 0.40 * max(dy, dv):
                continue
            top = min(y, v)
            bottom = max(y + dy, v + dv)
            inner = mask[top:bottom, x + dx + 1 : u - 1]
            if inner.shape[1] < 4 or not 0.019 < inner.mean() < 0.44:
                continue
            # A ruled box or plot border alone does not indicate paired notation.
            if max(mask[max(0, top - 2) : top + 3, x + dx : u].mean(axis=1), default=0) > 0.82:
                continue
            if (
                max(mask[bottom - 3 : min(h, bottom + 3), x + dx : u].mean(axis=1), default=0)
                > 0.82
            ):
                continue
            cols = (inner > 0).any(axis=0)
            if cols.mean() < 0.22 or (inner > 0).any(axis=1).sum() < max(5, dy * 0.26):
                continue
            top_rad = round(inner.shape[0] * 0.20)
            bottom_rad = round(inner.shape[0] * 0.82)
            horizontal = cv2.morphologyEx(
                inner, cv2.MORPH_OPEN, np.ones((1, max(7, round(inner.shape[1] * 0.40))), np.uint8)
            )
            split = bool(
                horizontal[top_rad:bottom_rad].any()
                and inner[:top_rad].mean() > 0.012
                and inner[bottom_rad:].mean() > 0.012
            )
            score = round(
                (min(dy, dv) / max(dy, dv)) * (1 - abs(y - v) / (1.1 * max(dy, dv)))
                + 0.20 * min(1.0, inner.mean() * 9)
                + 0.42 * split
                + 0.19 * min(1.0, min(dy, dv) / max(28, h * 0.14)),
                4,
            )
            candidates.append(
                dict(
                    left=[x, y, dx, dy],
                    right=[u, v, du, dv],
                    bbox=[x, top, u + du - x, bottom - top],
                    interior_horizontal=split,
                    score=score,
                )
            )
    selected = []
    for candidate in sorted(candidates, key=lambda p: -p["score"]):
        x, y, dx, dy = candidate["bbox"]
        if not any(
            abs(v["bbox"][0] - x) < 6
            and abs(v["bbox"][1] - y) < 7
            and abs(v["bbox"][2] - dx) < 9
            and abs(v["bbox"][3] - dy) < 9
            for v in selected
        ):
            selected.append(candidate)
        if len(selected) >= 8:
            break
    return selected


def describe(image):
    if image is None:
        return None
    h, w = image.shape[:2]
    if h < 65 or w < 100:
        return None
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (13, 13))
    found = []
    for op in (cv2.MORPH_TOPHAT, cv2.MORPH_BLACKHAT):
        ink = cv2.morphologyEx(gray, op, kernel)
        mask = (ink > max(18, float(np.percentile(ink, 91)) * 0.80)).astype(np.uint8)
        _, lab, stats, centres = cv2.connectedComponentsWithStats(mask)
        x, y, ww, hh, area = stats.T
        symbols = (
            (ww >= 2)
            & (ww <= w * 0.16)
            & (hh >= 3)
            & (hh <= h * 0.19)
            & (area >= 5)
            & (area <= ww * hh * 0.93)
        )
        symbols[0] = False
        if int(symbols.sum()) < 9:
            continue
        points = centres[symbols]
        if len(set((points[:, 0] // max(12, w // 12)).astype(int))) < 3:
            continue
        if len(set((points[:, 1] // max(8, h // 15)).astype(int))) < 2:
            continue
        focus = symbols[lab]
        fraction = float(focus.mean())
        if not 0.0025 < fraction < 0.24:
            continue
        bars = strokes(mask)
        score = (
            min(1.0, float(symbols.sum()) / 100) * 0.35
            + min(1.0, float(np.percentile(ink[focus], 65)) / 105) * 0.4
            + 0.25 * min(1.0, fraction / 0.07)
        )
        sig = cv2.resize(focus.astype(np.float32), (48, 32), interpolation=cv2.INTER_AREA)
        found.append((score + min(0.12, 0.045 * len(bars)), sig, bars))
    return max(found, key=lambda r: r[0]) if found else None


def similarity(a, b):
    return float(2 * np.minimum(a, b).sum() / max(0.01, float(a.sum() + b.sum())))


class Terminal:
    """A single original film packet clock, scene index and checked JPEG manifest."""

    def __init__(self, visual, folder):
        self.source = visual["video_sha256"]
        self.clock = dict(visual["packet_spans"])
        self.times = sorted(self.clock)
        self.scenes = visual["scene_frames"]
        self.registered = {f["pts_ms"]: f for f in visual.get("terminal_frames", [])}
        self.folder = Path(folder)
        self.descriptors = {}

    def _read(self, t):
        if t not in self.descriptors:
            f = self.registered[t]
            if f["video_sha256"] != self.source or f["end_ms"] != self.clock[t]:
                raise ValueError("Terminal frame belongs to another source interval")
            file = self.folder / f"{t}.jpg"
            with file.open("rb") as handle:
                data = handle.read((16 << 20) + 1)
            if len(data) > 16 << 20 or sha256(data).hexdigest() != f["frame_sha256"]:
                raise ValueError("Terminal JPEG checksum mismatch")
            self.descriptors[t] = describe(
                cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            )
        return self.descriptors[t]

    def select(self, start_ms, end_ms, previous_pts):
        if not 0 <= start_ms < end_ms or end_ms - start_ms > 200000:
            return []
        shown = [int(x) for x in previous_pts if 0 <= x < end_ms]
        low = max(start_ms, (max(shown) + 600 if shown else start_ms))
        if low >= end_ms:
            return []
        points = set()
        scenes = set()
        for v in self.scenes:
            if v["scene_end_ms"] < low or v["scene_start_ms"] >= end_ms:
                continue
            s = max(low, v["scene_start_ms"])
            e = min(end_ms - 1, v["scene_end_ms"])
            if e - s < 450:
                continue
            scenes.add((s, e))
            if low <= v["pts_ms"] < end_ms:
                points.add(v["pts_ms"])
        for s, e in scenes:
            j = bisect_left(self.times, round(s + 0.79 * (e - s)))
            if j < len(self.times) and self.times[j] <= e:
                points.add(self.times[j])
        candidates = sorted(points)
        if len(candidates) > 26:
            candidates = [
                candidates[i]
                for i in sorted(set(np.linspace(0, len(candidates) - 1, 26).round().astype(int)))
            ]
        references = [t for t in sorted(set(shown))[-3:] if t in self.clock]
        missing = sorted(set(candidates + references) - self.registered.keys())
        if missing:
            raise RequestFrames([(t, self.clock[t]) for t in missing])
        prior = [d[1] for t in references if (d := self._read(t))]
        pool = []
        for ms in candidates:
            end, desc = self.clock[ms], self._read(ms)
            if not desc or end > end_ms:
                continue
            quality, sig, bars = desc
            overlap = max((similarity(sig, q) for q in prior), default=0)
            if overlap > 0.92:
                continue
            rank = (
                0.48 * quality
                + 0.22 * (ms - low) / max(1, end_ms - low)
                + 0.19 * (1 - overlap)
                + 0.11 * min(1.0, len(bars) / 2)
            )
            pool.append((ms, end, sig, bars, quality, rank))
        selected = []
        while pool and len(selected) < 4:

            def utility(c):
                return c[-1] - 0.30 * max((similarity(c[2], q[2]) for q in selected), default=0)

            c = max(pool, key=utility)
            pool = [p for p in pool if p[0] != c[0]]
            if any(abs(c[0] - q[0]) < 1400 or similarity(c[2], q[2]) > 0.91 for q in selected):
                continue
            selected.append(c)
        return [
            dict(
                pts_ms=ms,
                end_ms=end,
                frame_sha256=self.registered[ms]["frame_sha256"],
                quality=round(quality, 5),
                bars=bars,
            )
            for ms, end, _, bars, quality, _ in selected
        ]


def enclosure(b):
    _, y, w, h = b["left"]
    _, v, d, j = b["right"]
    return (
        min(h, j) >= 20
        and min(h, j) / max(h, j) >= 0.78
        and abs(y - v) <= 0.23 * max(h, j)
        and max(w / h, d / j) <= 0.21
    )


def views(terminal, pool, event, previous_pts):
    choices = event.get("picture_units") or []
    if not choices and event.get("preferred"):
        choices = [event["anchor"]] + [u for u in event["preferred"] if u is not event["anchor"]]
    images = []
    shown = list(previous_pts)
    for i, u in enumerate(choices):
        key = pool.contained(u["start_ms"], u["end_ms"])
        if not key or u["text"] not in pool.rows[key]["quote"]:
            continue
        frames = terminal.select(u["start_ms"], u["end_ms"], shown)
        mark = i == 0 and event.get("require_mark")
        if mark:
            frames = [f for f in frames if any(enclosure(b) for b in f["bars"])]
            if not frames:
                return []
        if not frames:
            continue

        def score(f):
            return (
                max(
                    (
                        b["score"] * min(b["left"][3], b["right"][3])
                        for b in f["bars"]
                        if enclosure(b)
                    ),
                    default=0,
                )
                + f["quality"]
            )

        f = max(frames, key=score) if mark else frames[0]
        if images and (
            abs(images[-1]["pts_ms"] - f["pts_ms"]) < 1200
            or images[-1]["frame_sha256"] == f["frame_sha256"]
        ):
            continue
        images.append(
            dict(
                evidence_id=key,
                pts_ms=f["pts_ms"],
                end_ms=f["end_ms"],
                frame_sha256=f["frame_sha256"],
            )
        )
        shown.append(f["pts_ms"])
        if event.get("picture_units") or len(images) >= 2:
            break
    return images
