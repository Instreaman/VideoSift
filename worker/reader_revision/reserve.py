"""Reselect authenticated whole source units only when the ordinary source envelope cannot fit."""

import json
import math
import re
from collections import Counter, defaultdict

NEG = {
    "no",
    "not",
    "never",
    "without",
    "except",
    "cannot",
    "unless",
    "only",
    "before",
    "after",
    "maximum",
    "minimum",
    "increase",
    "decrease",
    "increases",
    "decreases",
    "positive",
    "negative",
}
STOP = set(
    (
        "a an this that these those we i you they are "
        "were is was the of it yes so there in at to "
        "and for as have has about what which with "
        "then here now can just going from does by "
        "do like if or on"
    ).split()
)
TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)?|[=<>±÷×→∇%^+−*/]", re.UNICODE)


def packed(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def check(v, msg):
    if not v:
        raise ValueError(msg)


def signature(text):
    tokens = TOKEN.findall(text)
    words = [w.casefold() for w in tokens]
    concepts = {w for w in words if w not in STOP}
    guards = [
        t
        for t in tokens
        if any(ch.isdigit() for ch in t)
        or len(t) > 1
        and t.isupper()
        or t.casefold() in NEG
        or not t[0].isalnum()
        or any(c in t for c in ("θ", "λ", "π", "μ"))
    ]
    return (tuple(words), concepts, tuple(guards))


def reserve(src, groups, units, required, header, cap):
    """Trim whole verified endpoints while preserving each continuous source span."""
    spans = []
    for segment, g in zip(src["segments"], groups, strict=True):
        ids = g["source_units"]
        check(
            ids == list(range(ids[0], ids[-1] + 1)) and g["evidence_id"] == segment["evidence_id"],
            "Non-contiguous or mismatched source group",
        )
        check(
            segment["text"] == " ".join(units[i]["text"] for i in ids),
            "Original source differs from whole verified units",
        )
        check(
            len({units[i]["island"] for i in ids}) == 1,
            "Different source islands within a citation",
        )
        by_time = {(u["start_ms"], u["end_ms"]): i for i in ids for u in [units[i]]}
        claims = {}
        for claim in g["claims"]:
            i = by_time[(claim["start_ms"], claim["end_ms"])]
            check(claim["proof"] and claim["text"] in units[i]["text"], "Unbound claim")
            claims[i] = claim
        spans.append(
            {
                "old": segment,
                "ids": ids.copy(),
                "claims": claims,
                "pinned": g["evidence_id"] in required,
            }
        )
    sig = {i: signature(u["text"]) for i, u in enumerate(units)}
    original_owner = {
        i: (j, offset) for j, a in enumerate(spans) for offset, i in enumerate(a["ids"])
    }

    def norm(t):
        return " ".join(t.split())

    def same_context(i, k):
        j, oi = original_owner[i]
        h, ok = original_owner[k]
        if (
            j != h
            and oi == ok
            and len(groups[j]["source_units"]) >= 2
            and norm(spans[j]["old"]["text"]) == norm(spans[h]["old"]["text"])
        ):
            return True
        if (
            abs(i - k) == 1
            and max(units[i]["start_ms"], units[k]["start_ms"])
            - min(units[i]["end_ms"], units[k]["end_ms"])
            <= 2000
        ):
            return True
        matches = []
        for delta in (-1, 1):
            if i + delta in original_owner and k + delta in original_owner:
                matches.append(norm(units[i + delta]["text"]) == norm(units[k + delta]["text"]))
        return bool(matches) and all(matches)

    omitted = []

    def source(a):
        ids = a["ids"]
        old = a["old"]
        left, right = units[ids[0]], units[ids[-1]]
        seg = dict(
            old,
            text=" ".join(units[i]["text"] for i in ids),
            start_ms=left["start_ms"],
            end_ms=right["end_ms"],
        )
        if seg != old:
            seg["evidence_id"] = f"speech_{left['word_first']:05}_{right['word_last']:05}"
            seg["origin"] = "asr" if any(units[i]["origin"] == "asr" for i in ids) else "subtitle"
        return seg

    def packet():
        segs = [source(a) for a in spans if a["ids"]]
        return dict(
            header, total_segments=len(segs), evidence=[dict(s, text_truncated=False) for s in segs]
        )

    initial = len(packed(packet()))
    strict = cap is None
    while strict or len(packed(packet())) > cap:
        active_shown = {i for a in spans for i in a["ids"] if i in a["claims"]}
        anchors = {e["support_unit"] for e in omitted if e["support_unit"] is not None}
        options = []
        for j, a in enumerate(spans):
            ids = a["ids"]
            shown = [i for i in ids if i in a["claims"]]
            if a["pinned"] or not ids:
                continue
            for i in {ids[0], ids[-1]}:
                if i in anchors:
                    continue
                exact, words, guard = sig[i]
                alternatives = []
                if not strict and i not in a["claims"] and len(ids) > 1:
                    alternatives.append((0, 1, 1, None, "non-displayed boundary context"))
                else:
                    for k in active_shown - {i}:
                        other, terms, other_guard = sig[k]
                        if not words or guard != other_guard:
                            continue
                        common = len(words & terms)
                        overlap = common / max(len(words), len(terms))
                        if strict:
                            recipient = spans[original_owner[k][0]]["claims"][k]["text"]
                            body = a["claims"].get(i, {}).get("text", "")
                            if (
                                norm(units[i]["text"]) == norm(units[k]["text"])
                                and (not body or norm(body) == norm(recipient))
                                and same_context(i, k)
                            ):
                                alternatives.append(
                                    (
                                        1,
                                        1,
                                        1,
                                        k,
                                        "literal whole-unit duplicate; a separate unchanged "
                                        "occurrence is retained",
                                    )
                                )
                        elif exact == other:
                            alternatives.append((1, 1, 1, k, "same utterance recurs"))
                        elif (
                            common >= 4
                            and overlap >= 0.8
                            and (
                                k in ids
                                or abs(units[i]["start_ms"] - units[k]["start_ms"]) <= 180000
                            )
                        ):
                            alternatives.append(
                                (
                                    2,
                                    overlap,
                                    common,
                                    k,
                                    "near-repeat with matching numeric, operator "
                                    "and polarity markers",
                                )
                            )
                        elif (
                            k in ids
                            and len(shown) >= 3
                            and common >= 3
                            and overlap >= 0.49
                            and not guard
                            and len(words - terms) <= 4
                        ):
                            alternatives.append(
                                (
                                    3,
                                    overlap,
                                    common,
                                    k,
                                    "neighboring statement on same topic; its separate "
                                    "wording is omitted",
                                )
                            )
                if not alternatives:
                    continue
                kind, sim, common, k, why = min(
                    alternatives,
                    key=lambda z: (
                        z[0],
                        -z[1],
                        -z[2],
                        999999 if z[3] is None else abs(i - z[3]),
                        z[3] or 0,
                    ),
                )
                # Keep each original topical group represented unless its sole statement is a
                # repeat elsewhere.
                if len(shown) == 1 and i in shown and (len(ids) > 1 or kind > 2):
                    continue
                options.append((kind, -sim, -len(units[i]["text"].encode()), -i, j, i, k, why))
        if not options:
            if strict and omitted and len(packed(packet())) < initial:
                break
            return None, omitted, initial, len(packed(packet()))
        _, _, _, _, j, i, k, why = min(options)
        spans[j]["ids"].remove(i)
        omitted.append(
            {
                "unit": i,
                "start_ms": units[i]["start_ms"],
                "end_ms": units[i]["end_ms"],
                "text": units[i]["text"],
                "original_evidence_id": spans[j]["old"]["evidence_id"],
                "support_unit": k,
                "reason": why,
            }
        )
    data = [
        (source(a), a["ids"], [a["claims"][i] for i in a["ids"] if i in a["claims"]])
        for a in spans
        if a["ids"]
    ]
    check(
        all(cl for seg, ids, cl in data)
        and len({e["evidence_id"] for e, _, _ in data}) == len(data),
        "Emptied or duplicated source",
    )
    return data, omitted, initial, len(packed(packet()))


TEACH = re.compile(
    r"\b(?:because|therefore|whereas|means|defined|equals?|assum(?:e|ing)|unless|implies|requires?|provided|consequently|result|condition|opposite|proportion|contrast|difference|reason)\b",
    re.I,
)
FRAMING = re.compile(
    r"\b(?:welcome|in this video|hope you|pause "
    r"the video|thank you|let us now|let's now|next "
    r"video|previous video|as you (?:know|can see))\b",
    re.I,
)


def build(src, groups, units, required, header, target, mode, windows):
    owners = {}
    claims = {}
    orig = {}
    weights = {}
    terms = {}
    must = defaultdict(set)
    pinned_claims = set()
    groups_by_id = {}
    for j, (s, g) in enumerate(zip(src["segments"], groups, strict=True)):
        ix = g["source_units"]
        eid = g["evidence_id"]
        check(
            ix == list(range(ix[0], ix[-1] + 1))
            and s["evidence_id"] == eid
            and s["text"] == " ".join(units[i]["text"] for i in ix),
            "Original source group does not match continuous units",
        )
        check(
            len({units[i]["island"] for i in ix}) == 1 and not any(i in owners for i in ix),
            "Overlapping or disconnected original sources",
        )
        orig[j] = s
        groups_by_id[eid] = j
        for i in ix:
            owners[i] = j
        clocks = {(units[i]["start_ms"], units[i]["end_ms"]): i for i in ix}
        for c in g["claims"]:
            i = clocks[(c["start_ms"], c["end_ms"])]
            check(c.get("proof") and c["text"] in units[i]["text"], "Unmatched source claim")
            claims[i] = c
        mapped = windows.get(eid, [])
        # If a provenance category unknown to this version was marked by the old renderer,
        # retain its entire original span.
        if eid in required and not mapped:
            for i in ix:
                must[i].add("unclassified required original source")
            pinned_claims.update(i for i in ix if i in claims)
        for a, b, reason in mapped:
            inside = [i for i in ix if units[i]["start_ms"] < b and a < units[i]["end_ms"]]
            # A still can sit between words. Preserve the unbroken source around the actual packet.
            if not inside or min(units[i]["start_ms"] for i in inside) > a:
                earlier = [i for i in ix if units[i]["start_ms"] <= a]
                if earlier:
                    inside.append(earlier[-1])
            if not inside or max(units[i]["end_ms"] for i in inside) < b:
                later = [i for i in ix if units[i]["end_ms"] >= b]
                if later:
                    inside.append(later[0])
            check(inside, "Protected instant lacks original owned source")
            touched = range(min(inside), max(inside) + 1)
            for i in touched:
                must[i].add(reason)
            hits = [i for i in touched if i in claims]
            if not hits:
                hits = [
                    min(
                        (i for i in ix if i in claims),
                        key=lambda i: min(
                            abs(units[i]["start_ms"] - b), abs(units[i]["end_ms"] - a)
                        ),
                    )
                ]
                # Keep attachment and its displayed owner in the same continuous citation.
                for i in range(min(min(inside), hits[0]), max(max(inside), hits[0]) + 1):
                    must[i].add("continuous visual owner")
            pinned_claims.update(hits)
    check(set(owners) and set(claims), "An empty source cannot pass")
    boundaries = (
        min(r["start_ms"] for r in orig.values()),
        max(r["end_ms"] for r in orig.values()),
    )

    def window(i):
        return min(
            11,
            int(
                12
                * ((units[i]["start_ms"] + units[i]["end_ms"]) / 2 - boundaries[0])
                / max(1, boundaries[1] - boundaries[0])
            ),
        )

    for i in claims:
        sig = signature(claims[i]["text"])
        terms[i] = sig[1]
    df = Counter(t for i in terms for t in terms[i])
    for i, c in claims.items():
        text = c["text"]
        _, tokens, guards = signature(text)
        idf = sum(math.log((1 + len(claims)) / (1 + df[t])) for t in tokens) / max(1, len(tokens))
        weights[i] = round(
            min(3, idf)
            + min(1.2, len(tokens) / 15)
            + 0.7 * bool(TEACH.search(text))
            + 0.45 * bool(guards)
            - 1.8 * bool(FRAMING.search(text))
            - 0.8 * text.rstrip().endswith("?"),
            5,
        )

    def packet(data):
        return len(
            packed(
                dict(
                    header,
                    total_segments=len(data),
                    evidence=[dict(seg, text_truncated=False) for seg, ids, c in data],
                )
            )
        )

    def make(selected, source_units):
        runs = []
        for j, g in enumerate(groups):
            region = []
            for i in g["source_units"]:
                if i in source_units:
                    if region and i != region[-1][-1] + 1:
                        region.append([])
                    if not region:
                        region.append([])
                    region[-1].append(i)
            # Each returned card contains a substantive displayed clause. Attach any source-
            # only core to the nearest displayed run.
            while any(not set(r) & selected for r in region):
                idx = next(k for k, r in enumerate(region) if not set(r) & selected)
                if len(region) == 1:
                    region = []
                    break
                options = []
                if idx:
                    options.append((region[idx][0] - region[idx - 1][-1], idx - 1))
                if idx + 1 < len(region):
                    options.append((region[idx + 1][0] - region[idx][-1], idx))
                merge = min(options)[1]
                region[merge : merge + 2] = [
                    list(range(region[merge][0], region[merge + 1][-1] + 1))
                ]
            runs.extend((j, r) for r in region)

        # Only join within the same original verified island, preserving intervening words verbatim.
        # If intervals are near one another, a single source may cost fewer bytes than two
        # citation headers.
        def info(pair):
            j, r = pair
            old = orig[j]
            u, v = units[r[0]], units[r[-1]]
            seg = dict(
                old,
                start_ms=u["start_ms"],
                end_ms=v["end_ms"],
                text=" ".join(units[i]["text"] for i in r),
            )
            if seg != old:
                seg.update(
                    evidence_id=f"speech_{u['word_first']:05}_{v['word_last']:05}",
                    origin="asr" if any(units[i]["origin"] == "asr" for i in r) else "subtitle",
                )
            return seg, r, [claims[i] for i in r if i in selected]

        while True:
            opts = []
            for j in range(len(runs) - 1):
                (a, left), (b, right) = runs[j : j + 2]
                if a != b:
                    continue
                merged = (a, list(range(left[0], right[-1] + 1)))
                cost = (
                    len(packed(info(merged)[0]))
                    - sum(len(packed(info(pair)[0])) for pair in runs[j : j + 2])
                    - 22
                )
                opts.append((cost, j, merged))
            if not opts:
                break
            change, j, merged = min(opts)
            if len(runs) <= 32 and change >= 0:
                break
            runs[j : j + 2] = [merged]
        result = list(map(info, runs))
        check(0 < len(result) <= 32 and all(v[2] for v in result), "Source assembly failed")
        return result

    original = list((orig[j], g["source_units"], g["claims"]) for j, g in enumerate(groups))
    initial = packet(original)
    chosen = set(claims)
    if mode == "partial":
        # Use unmodified historical ranking; return the actual surviving prefix/suffix, even
        # when its fixed target was missed.
        _, ordinary, _, _ = reserve(src, groups, units, required, header, 1)
        removed = {v["unit"] for v in ordinary}
        if not removed:
            return None
        chosen -= removed
        data = make(chosen, set(owners) - removed)
        {v["unit"]: v["reason"] for v in ordinary}
    else:
        chosen = set(pinned_claims)
        # With no required speech or images, a nonempty contract still requires one genuine
        # source. Pick the smallest verified unit at the terminal floor.
        if not chosen:
            first = (
                min(claims, key=lambda i: len(units[i]["text"].encode()))
                if mode == "floor"
                else max(claims, key=lambda i: (weights[i], -i))
            )
            chosen.add(first)
        data = make(chosen, set(must) | chosen)
        if mode != "floor":
            slots = set(claims) - chosen
            bucket = Counter(map(window, chosen))
            concepts = Counter(t for j in chosen for t in terms[j])
            # First represent uncovered time bins, then favor nonrepeated concepts and
            # instructional statements; break ties in source order.
            while slots:

                def importance(i):
                    novel = sum(1 / (1 + concepts[t]) for t in terms[i]) / max(1, len(terms[i]))
                    return (
                        not bucket[window(i)],
                        weights[i] + 1.6 * novel - 0.35 * bucket[window(i)],
                        -i,
                    )

                i = max(slots, key=importance)
                slots.remove(i)
                option = make(chosen | {i}, set(must) | chosen | {i})
                if packet(option) > target:
                    continue
                data = option
                chosen.add(i)
                bucket[window(i)] += 1
                concepts.update(terms[i])
    total = packet(data)
    shown = {i for _, ids, cc in data for i in ids if i in chosen}

    return data if total < initial or shown != set(claims) or mode == "floor" else None


def options(speech, visual, header):
    units = speech["units"]
    original = speech["cards"]
    src = {"segments": [c["segment"] for c in original]}
    groups = []
    windows = defaultdict(list)

    def protect(a, b, reason):
        for rec in original:
            seg = rec["segment"]
            if seg["start_ms"] <= a < b <= seg["end_ms"]:
                windows[seg["evidence_id"]].append((a, b, reason))

    for rec in original:
        seg = rec["segment"]
        claims = [dict(units[c["unit_index"]], text=c["text"]) for c in rec["members"]]
        groups.append(
            dict(
                evidence_id=seg["evidence_id"],
                source_units=rec["source_unit_indices"],
                claims=claims,
            )
        )
    for relation in speech["configuration_cards"]:
        for v in relation["support"]:
            protect(v["start_ms"], v["end_ms"], "configuration")
    from .dimensions import acoustic_conflicts

    obs = speech["observations"]["observations"]
    for group in groups:
        for c in group["claims"]:
            if (
                c.get("origin") == "subtitle"
                and len(
                    acoustic_conflicts(
                        c["text"], c["start_ms"], c["end_ms"], obs["words"], obs["alternate_words"]
                    )
                )
                == 1
            ):
                protect(c["start_ms"], c["end_ms"], "disputed unit")
    for g in visual.get("measurements", []):
        for f in g["frames"]:
            protect(f["pts_ms"], f["end_ms"], "measurement")
        for u in g["source_context"]:
            protect(u["start_ms"], u["end_ms"], "measured statement")
    clock = dict(visual.get("packet_spans", []))
    for r in visual.get("regions", []):
        ts = round(r["timestamp_us"] / 1000)
        if ts in clock:
            protect(ts, clock[ts], "authenticated display")
    required = set(windows)
    chunks = []

    def records(data):
        result = []
        for seg, indices, claims in data:
            lookup = {(units[i]["start_ms"], units[i]["end_ms"]): i for i in indices}
            result.append(
                dict(
                    segment=seg,
                    source_unit_indices=indices,
                    members=[
                        dict(unit_index=lookup[(c["start_ms"], c["end_ms"])], text=c["text"])
                        for c in claims
                    ],
                )
            )
        return result

    for target in (28 * 1024, 24 * 1024, None):
        data, _, initial, _ = reserve(src, groups, units, required, header, target)
        if data:
            r = records(data)
            if r not in chunks:
                chunks.append(r)
                yield r
    variants = [
        ("partial", None),
        ("coverage", min(28 * 1024, max(1, initial - 4096))),
        ("coverage", min(20 * 1024, max(1, initial * 2 // 3))),
        ("floor", None),
    ]
    for mode, target in variants:
        data = build(src, groups, units, required, header, target, mode, windows)
        if data:
            r = records(data)
            if r not in chunks:
                chunks.append(r)
                yield r
