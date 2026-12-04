"""Select legible source frames and verify the continuous shot around an observation."""

import bisect
import hashlib

import cv2
import numpy as np
from reader_visual.boards import board


class MissingFrames(Exception):
    def __init__(self, spans):
        self.spans = spans


class MissingClips(Exception):
    def __init__(self, spans):
        self.spans = spans


class Scenes:
    def __init__(self, visual, directory):
        self.directory = directory
        self.clock = dict(visual.get("packet_spans", []))
        self.pts = sorted(self.clock)
        self.scenes = visual.get("scene_frames", [])
        self.raw = {q["pts_ms"]: q for q in visual.get("terminal_frames", [])}
        self.clips = {(q["start_ms"], q["end_ms"]): q for q in visual.get("continuous_clips", [])}

    def images(self, spans):
        missing = [(a, b) for a, b in sorted(set(spans)) if a not in self.raw]
        if missing:
            raise MissingFrames(missing)
        for a, b in spans:
            item = self.raw[a]
            if item["end_ms"] != b:
                raise ValueError("Original frame clock changed")
            buf = (self.directory / f"{a}.jpg").read_bytes()
            if hashlib.sha256(buf).hexdigest() != item["frame_sha256"]:
                raise ValueError("Original frame bytes changed")
            img = cv2.imdecode(np.frombuffer(buf, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError("Original frame could not be decoded")
            yield a, b, img, item["frame_sha256"]

    def choose(self, owner, unit, interval, *, structure=False):
        lower = max(interval[0], owner["start_ms"])
        upper = min(interval[1], owner["end_ms"])
        if lower >= upper or not self.pts:
            return None
        pivot = (unit["start_ms"] + unit["end_ms"]) / 2
        candidates = []

        def packet(t):
            i = bisect.bisect_left(self.pts, t)
            if i < len(self.pts):
                a = self.pts[i]
                b = self.clock[a]
                if lower <= a < b <= upper:
                    return a, b
            return None

        for scene in self.scenes:
            lo = max(lower, scene["scene_start_ms"])
            z = min(upper, scene["scene_end_ms"])
            if lo > z:
                continue
            quality = scene["quality"]
            if structure:
                quality += 0.35 * min(14, max(0, scene.get("structure_score", 0)))
            instant = packet(scene["pts_ms"])
            if instant and instant[0] == scene["pts_ms"]:
                candidates.append((quality - abs(instant[0] - pivot) / 1500, instant))
            instant = packet(round((lo + z) / 2)) if z - lo >= 700 else None
            if instant:
                candidates.append((quality - abs(instant[0] - pivot) / 1500 - 1, instant))
        if not candidates:
            for weight in (0.3, 0.55, 0.78):
                instant = packet(round(lower + weight * (upper - lower)))
                if instant:
                    candidates.append((0, instant))
        choices = {}
        for quality, span in sorted(candidates, key=lambda q: (-q[0], q[1])):
            choices.setdefault(span, quality)
            if len(choices) == 5:
                break
        ranked = []
        for a, b, img, h in self.images(choices):
            metrics = board(img)
            if metrics:
                score = metrics[1] + min(30, max(0, choices[(a, b)])) * 0.2 - abs(a - pivot) / 3500
                appearance = cv2.resize(
                    cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (64, 40), interpolation=cv2.INTER_AREA
                )
                ranked.append((score, a, b, appearance, h))
        if not ranked:
            return None
        _, s, e, appearance, h = max(ranked, key=lambda v: v[0])
        clips = []
        for half in (5500, 3200, 1600):
            lo = self.pts[bisect.bisect_left(self.pts, max(owner["start_ms"], s - half))]
            j = bisect.bisect_right(self.pts, min(owner["end_ms"] - 1, s + half)) - 1
            hi = self.clock[self.pts[j]]
            if hi > owner["end_ms"] and j > 0:
                hi = self.clock[self.pts[j - 1]]
            if lo <= s < e <= hi and hi - lo >= 2200 and (lo, hi) not in clips:
                clips.append((lo, hi))
        missing = [x for x in clips if x not in self.clips]
        if missing:
            raise MissingClips(missing)
        clip = next((x for x in clips if self.clips[x]["verified"]), None)
        return dict(pts_ms=s, end_ms=e, frame_sha256=h), appearance, clip
