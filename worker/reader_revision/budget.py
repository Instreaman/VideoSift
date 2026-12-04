"""One continuous source per citation. Any join preserves the words in the gap."""

import copy
import hashlib
import json
import re


def identifier(prefix, *values):
    raw = json.dumps(values, sort_keys=True, ensure_ascii=False).encode()
    return prefix + "_" + hashlib.sha256(raw).hexdigest()[:18]


def norm(t):
    return re.sub(r"[^\w']", "", t.casefold())


class SourceCapacity(ValueError):
    """A source cannot be added within the byte budget."""


class Budget:
    def __init__(self, notes, claim_map, units, first, second, header):
        self.header = {k: v for k, v in header.items() if k not in ("evidence", "total_segments")}
        self.first, self.second = first, second
        self.rows = {}
        self.alias = {}
        self.joins = []
        by_id = {r["evidence_id"]: r for r in claim_map}
        for row in notes["citations"]:
            eid = row["evidence_id"]
            g = by_id[eid]
            indices = g["source_units"]
            self.rows[eid] = dict(
                **row,
                kind="speech",
                first=units[indices[0]]["word_first"],
                last=units[indices[-1]]["word_last"],
                island_first=units[indices[0]]["island"],
                island_last=units[indices[-1]]["island"],
            )
            self.alias[eid] = eid

    def resolve(self, eid):
        while eid != self.alias[eid]:
            eid = self.alias[eid]
        return eid

    def bytes(self):
        wire = [
            {
                k: v
                for k, v in r.items()
                if k not in ("first", "last", "island_first", "island_last")
            }
            for r in self.rows.values()
        ]
        return len(
            json.dumps(
                dict(self.header, total_segments=len(wire), evidence=wire),
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        )

    def contained(self, s, e):
        ids = [
            k
            for k, v in self.rows.items()
            if v["kind"] == "speech" and v["start_ms"] <= s and e <= v["end_ms"]
        ]
        return ids[0] if len(ids) == 1 else None

    def bridge(self, a, b):
        if a["kind"] != "speech" or b["kind"] != "speech":
            return None
        gap = b["start_ms"] - a["end_ms"]
        if not 0 <= gap <= 3200 or b["end_ms"] - a["start_ms"] > 75000 or a["last"] >= b["first"]:
            return None
        left = self.first[a["last"] + 1 : b["first"]]
        if len(left) > 10:
            return None
        if a["island_last"] == b["island_first"]:
            # The original selector certified this one island. Its gap consists
            # only of acoustically aligned filler or an existing verified pause.
            return " ".join(w[0] for w in left)
        right = [w for w in self.second if a["end_ms"] <= (w[1] + w[2]) / 2 < b["start_ms"]]
        if not left or any(not norm(w[0]) for w in left):
            return None
        if [norm(w[0]) for w in left] != [norm(w[0]) for w in right] or any(
            max(abs(i[1] - j[1]), abs(i[2] - j[2])) > 300 for i, j in zip(left, right, strict=False)
        ):
            return None
        points = (
            [(a["end_ms"], a["end_ms"])]
            + [(w[1], w[2]) for w in left]
            + [(b["start_ms"], b["start_ms"])]
        )
        if any(n[0] - p[1] > 900 for p, n in zip(points, points[1:], strict=False)):
            return None
        return " ".join(w[0] for w in left)

    def merge(self, a, b, gap):
        aid, bid = a["evidence_id"], b["evidence_id"]
        key = identifier("continuous", aid, bid, gap)
        quote = " ".join(t for t in (a["quote"], gap, b["quote"]) if t)
        self.rows[key] = dict(
            evidence_id=key,
            start_ms=a["start_ms"],
            end_ms=b["end_ms"],
            quote=quote,
            kind="speech",
            first=a["first"],
            last=b["last"],
            island_first=a["island_first"],
            island_last=b["island_last"],
        )
        del self.rows[aid], self.rows[bid]
        self.alias[aid] = self.alias[bid] = self.alias[key] = key
        self.joins.append(
            dict(
                left=aid,
                right=bid,
                result=key,
                gap=gap,
                gap_start_ms=a["end_ms"],
                gap_end_ms=b["start_ms"],
            )
        )
        return key

    def insert(self, row):
        key = row["evidence_id"]
        if key in self.rows:
            return key
        self.rows[key] = row
        self.alias[key] = key
        if len(self.rows) > 32:
            speech = sorted(
                (u for u in self.rows.values() if u["kind"] == "speech"),
                key=lambda u: u["start_ms"],
            )
            alternatives = []
            for a, b in zip(speech, speech[1:], strict=False):
                gap = self.bridge(a, b)
                if gap is not None:
                    alternatives.append(
                        (len(gap.split()), b["end_ms"] - a["start_ms"], a["start_ms"], a, b, gap)
                    )
            if not alternatives:
                del self.rows[key], self.alias[key]
                return None
            _, _, _, a, b, gap = min(alternatives, key=lambda x: x[:3])
            self.merge(a, b, gap)
        if self.bytes() > 32768:
            raise SourceCapacity("Source budget exceeded")
        return self.resolve(key)

    def speech(self, u):
        key = self.contained(u["start_ms"], u["end_ms"])
        if key:
            return key
        eid = identifier("speech", u["start_ms"], u["end_ms"], u["text"])
        return self.insert(
            dict(
                evidence_id=eid,
                start_ms=u["start_ms"],
                end_ms=u["end_ms"],
                quote=u["text"],
                kind="speech",
                first=u["word_first"],
                last=u["word_last"],
                island_first=u["island"],
                island_last=u["island"],
            )
        )

    def transaction(self, work):
        before = copy.deepcopy((self.rows, self.alias, self.joins))
        try:
            value = work()
            if value is not None and self.bytes() <= 32768:
                return value
        except SourceCapacity:
            pass
        self.rows, self.alias, self.joins = before
        return None
