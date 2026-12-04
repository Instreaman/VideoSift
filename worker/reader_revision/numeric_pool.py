"""Preserve old sources while adding time-bounded verified speech and measuring its real
packet."""

import hashlib
import json
from bisect import bisect_left
from copy import deepcopy

from .numeric_revisions import norm


def compact(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":")).encode()


def eid(a, b, quote):
    return "source_" + hashlib.sha256(compact([a, b, quote])).hexdigest()[:16]


def inside(u, r):
    return r["start_ms"] <= u["start_ms"] < u["end_ms"] <= r["end_ms"] and u["text"] in r["quote"]


class Pool:
    def __init__(self, rows, units, one, two, allow_expansion=True):
        self.rows = [dict(r, previous=[r["evidence_id"]]) for r in rows]
        self.units = units
        self.one = one
        self.two = two
        self.allow_expansion = allow_expansion
        self.a = [w[1] for w in one]
        self.b = [w[1] for w in two]
        self.modified = False
        self.trail = []
        self.proofs = {}

    def fork(self):
        trial = object.__new__(type(self))
        trial.__dict__ = dict(
            self.__dict__,
            rows=deepcopy(self.rows),
            trail=list(self.trail),
            proofs=dict(self.proofs),
        )
        return trial

    def exact_gap(self, lo, hi):
        if hi < lo or hi - lo > 6500:
            return None

        def words(ws, t):
            start = bisect_left(t, lo - 35)
            stop = bisect_left(t, hi)
            return [
                (i, w[0])
                for i, w in enumerate(ws[start:stop], start)
                if w[1] >= lo - 35 and w[2] <= hi + 35
            ]

        a = words(self.one, self.a)
        b = words(self.two, self.b)
        if not a and not b:
            return ("", []) if hi - lo <= 1250 else None
        if not a or a[-1][0] - a[0][0] + 1 != len(a):
            return None
        left = " ".join(w for _, w in a)
        right = " ".join(w for _, w in b)
        if norm(left) != norm(right) or len(a) > 20:
            return None
        return left, [dict(kind="words", first=a[0][0], last=a[-1][0])]

    def bridge(self, lo, hi):
        if hi - lo > 35000 or hi < lo:
            return
        direct = self.exact_gap(lo, hi)
        if direct is not None:
            return [direct] if direct[0] else []
        covered = []
        now = lo
        for q in self.units:
            if q["start_ms"] < now or q["end_ms"] > hi or not q.get("proof"):
                continue
            gap = self.exact_gap(now, q["start_ms"])
            if gap is None:
                continue
            if gap[0]:
                covered.append(gap)
            covered.append((q["text"], self.parts(q)))
            now = q["end_ms"]
        tail = self.exact_gap(now, hi)
        if tail is not None:
            return covered + ([tail] if tail[0] else [])

    def combine(self, left, r, maxgap):
        if (
            left["kind"] != "speech"
            or r["kind"] != "speech"
            or not 0 <= r["start_ms"] - left["end_ms"] <= maxgap
        ):
            return
        middle = self.bridge(left["end_ms"], r["start_ms"])
        if middle is None:
            return
        text = " ".join([left["quote"], *(t for t, _ in middle), r["quote"]])
        result = eid(left["start_ms"], r["end_ms"], text)
        self.proofs[result] = dict(
            left=left["evidence_id"],
            right=r["evidence_id"],
            result=result,
            bridge_parts=[p for _, parts in middle for p in parts],
        )
        return dict(
            evidence_id=eid(left["start_ms"], r["end_ms"], text),
            start_ms=left["start_ms"],
            end_ms=r["end_ms"],
            quote=text,
            kind="speech",
            previous=left["previous"] + r["previous"],
        )

    def register(self, u):
        if any(inside(u, r) for r in self.rows):
            return True
        # Mixed scene or visual-only evidence is never submitted to the speech-only native adapter.
        if not self.allow_expansion or any(r["kind"] != "speech" for r in self.rows):
            return False
        if any(r["start_ms"] < u["end_ms"] and u["start_ms"] < r["end_ms"] for r in self.rows):
            return False
        row = dict(
            kind="speech",
            evidence_id=eid(u["start_ms"], u["end_ms"], u["text"]),
            quote=u["text"],
            start_ms=u["start_ms"],
            end_ms=u["end_ms"],
            previous=[],
        )
        self.rows.append(row)
        self.rows.sort(key=lambda q: q["start_ms"])
        self.modified = True
        while True:
            options = []
            for i, (a, b) in enumerate(zip(self.rows, self.rows[1:], strict=False)):
                if a is not row and b is not row and len(self.rows) <= 32:
                    continue
                # Combine previous sources only over a short, fully recovered audio gap.
                limit = 6200 if a is not row and b is not row else 35000
                joined = self.combine(a, b, limit)
                if joined:
                    added = (
                        len(joined["quote"].encode())
                        - len(a["quote"].encode())
                        - len(b["quote"].encode())
                    )
                    if len(self.rows) <= 32 and added >= 105:
                        continue
                    options.append((added, b["start_ms"] - a["end_ms"], i, joined))
            if not options:
                break
            added, gap, i, q = min(options, key=lambda v: v[:3])
            a, b = self.rows[i : i + 2]
            self.trail.append(
                dict(
                    left=a["evidence_id"],
                    right=b["evidence_id"],
                    new=q["evidence_id"],
                    gap_ms=gap,
                    added_source_bytes=added,
                )
            )
            self.rows[i : i + 2] = [q]
            if a is row or b is row:
                row = q
        return len(self.rows) <= 32

    def owner(self, u):
        r = [r for r in self.rows if inside(u, r)]
        if len(r) != 1:
            raise ValueError("Claim needs one exact source")
        return r[0]["evidence_id"]

    def mapping(self):
        return {sid: r["evidence_id"] for r in self.rows for sid in r["previous"]}

    def packet_rows(self):
        return [{k: v for k, v in r.items() if k != "previous"} for r in self.rows]


class ComparisonPool(Pool):
    """Preserve the old citation boundaries unless one new, adjacent clause needs a slot."""

    def register(self, u):
        if any(inside(u, r) for r in self.rows):
            return True
        if not self.allow_expansion or any(r["kind"] != "speech" for r in self.rows):
            return False
        if any(r["start_ms"] < u["end_ms"] and u["start_ms"] < r["end_ms"] for r in self.rows):
            return False
        new = dict(
            kind="speech",
            evidence_id=eid(u["start_ms"], u["end_ms"], u["text"]),
            quote=u["text"],
            start_ms=u["start_ms"],
            end_ms=u["end_ms"],
            previous=[],
        )
        rows = sorted([*self.rows, new], key=lambda v: v["start_ms"])
        if len(rows) <= 32:
            self.rows = rows
            self.modified = True
            return True
        options = []
        for i, (left, right) in enumerate(zip(rows, rows[1:], strict=False)):
            if new is not left and new is not right:
                continue
            joined = self.combine(left, right, 6500)
            if joined:
                added = (
                    len(joined["quote"].encode())
                    - len(left["quote"].encode())
                    - len(right["quote"].encode())
                )
                options.append((added, right["start_ms"] - left["end_ms"], i, joined))
        if not options:
            return False
        added, gap, i, chosen = min(options, key=lambda v: v[:3])
        left, right = rows[i : i + 2]
        self.trail.append(
            dict(
                left=left["evidence_id"],
                right=right["evidence_id"],
                new=chosen["evidence_id"],
                gap_ms=gap,
                added_source_bytes=added,
            )
        )
        rows[i : i + 2] = [chosen]
        self.rows = rows
        self.modified = True
        return True


class ScopePool(ComparisonPool):
    def register(self, unit):
        if super().register(unit):
            return True
        return Pool.register(self, unit)


class SourcePool(ScopePool):
    def register(self, unit):
        if any(inside(unit, row) for row in self.rows):
            return True
        if all(row["kind"] == "speech" for row in self.rows):
            return super().register(unit)
        if not self.allow_expansion or any(
            r["start_ms"] < unit["end_ms"] and unit["start_ms"] < r["end_ms"] for r in self.rows
        ):
            return False
        fresh = dict(
            kind="speech",
            evidence_id=eid(unit["start_ms"], unit["end_ms"], unit["text"]),
            quote=unit["text"],
            start_ms=unit["start_ms"],
            end_ms=unit["end_ms"],
            previous=[],
        )
        choices = []
        for i, r in enumerate(self.rows):
            if (
                r["kind"] != "speech"
                or len(r["previous"]) != 1
                or r["previous"][0] not in self.native_ids
            ):
                continue
            left, right = sorted([r, fresh], key=lambda x: x["start_ms"])
            q = self.combine(left, right, 1250)
            if q:
                choices.append((right["start_ms"] - left["end_ms"], i, q))
        if not choices:
            return False
        gap, i, q = min(choices, key=lambda x: (x[0], x[1]))
        old = self.rows[i]
        self.trail.append(
            dict(
                left=old["evidence_id"],
                new=q["evidence_id"],
                gap_ms=gap,
                only_native_speech_extended=True,
            )
        )
        self.rows[i] = q
        self.modified = True
        return True
