"""Allow a shorter acoustic span only when its new edges are corroborated."""

import bisect

from .cards import body_text
from .matching import compare, contiguous, match_near, norm, protected, recover, sentences


def slide_support(critical, lo, hi, screens, words):
    if not critical:
        return False
    for ms, text in screens:
        if lo - 4000 <= ms <= hi + 4000:
            slide = norm(text)
            if all(v in slide for v in critical) and compare(words, slide)[0] >= 0.55:
                return True
    return False


def passage_anchor(
    text, lo, hi, cues, alignment, one, two, times1, times2, screens, same_embedded, matcher
):
    rows = alignment[lo : hi + 1]
    a0, b0 = cues[lo]["start_ms"], cues[hi]["end_ms"]
    known = all(right_word["status"] in ("supported", "retimed") for right_word in rows)
    if any(
        y["start_ms"] < x["start_ms"] or y["start_ms"] - x["end_ms"] > 3200
        for x, y in zip(rows, rows[1:], strict=False)
    ):
        known = False
    a, b = (rows[0]["start_ms"], rows[-1]["end_ms"]) if known else (a0, b0)
    normalized = norm(text)
    if not normalized:
        return None
    if b - a > max(b0 - a0 + 4500, 1200 * len(normalized) + 3000) or b <= a:
        return None
    neighbors = alignment[max(0, lo - 2) : lo] + alignment[hi + 1 : hi + 3]
    nearby = sum(
        right_word["status"] in ("supported", "retimed")
        and abs(right_word["start_ms"] - right_word["original_start_ms"]) < 2300
        for right_word in neighbors
    )
    options = []
    for words, times in ((one, times1), (two, times2)):
        hit = matcher(text, words, times, a, b, 1600)
        if hit and contiguous(hit, words):
            options.append((min(hit["coverage"], hit["precision"]), hit))
    if not options:
        return None
    score, h = max(options, key=lambda row: (row[0], row[1]["edges"]))
    relevant = [h for v, h in options if h["coverage"] >= 0.56 and h["precision"] >= 0.65]
    sensitive = protected(normalized)
    if not known:
        if not same_embedded or nearby < 1 or score < 0.66 or h["coverage"] < 0.69:
            return None
        # An edited version cannot be repaired by matching a repeated keyword in a remote passage.
        if h["end"] < a - 500 or h["start"] > b + 500:
            return None
        if sensitive and not any(
            hit["sensitive_ok"] and hit["coverage"] >= 0.72 for hit in relevant
        ):
            if not slide_support(sensitive, a, b, screens, normalized):
                return None
        words1 = [row[0] for row in one if h["start"] <= row[1] <= h["end"]]
        words2 = [row[0] for row in two if h["start"] <= row[1] <= h["end"]]
        # Presence/absence of protected words may reverse a statement even without digits.
        if (
            not sensitive
            and any(not hit["sensitive_ok"] for hit in relevant)
            and not any(hit["sensitive_ok"] for hit in relevant)
        ):
            return None
        supported = set(norm(" ".join(words1 + words2)))
        content = [w for w in normalized if len(w) >= 4]
        if len({w for w in content if w not in supported}) > max(2, int(len(set(content)) * 0.22)):
            return None
    elif not relevant:
        return None
    # Keep a short cue envelope when recognition omits a sentence edge, narrowed by local words.
    start = h["start"]
    end = h["end"]
    if not h["edges"] and len(rows) == 1 and known:
        start = max(a, start - 650)
        end = min(b, end + 650)
    left_word = bisect.bisect_left(times1, start - 70)
    right_word = bisect.bisect_right(times1, end - 30) - 1
    if left_word > right_word or left_word >= len(one):
        return None
    if any(one[j + 1][1] - one[j][2] > 2500 for j in range(left_word, right_word)):
        return None
    if end - start > max(12500, 1050 * len(normalized) + 2500):
        return None
    return dict(
        text=text,
        start_ms=one[left_word][1],
        end_ms=one[right_word][2],
        word_first=left_word,
        word_last=right_word,
        official_first=lo + 1,
        official_last=hi + 1,
        origin="subtitle",
        proof="aligned_authored_region"
        if known
        else "matching_embedded_caption_local_speech_and_neighbors",
        source_coverage=round(h["coverage"], 3),
        source_precision=round(h["precision"], 3),
    )


def sources(cues, align, first, second, screens, same_embedded, matcher=match_near):
    baseline, _ = recover(cues, align, first, second, screens, matcher)
    t1 = [w[1] for w in first]
    t2 = [w[1] for w in second]
    prior = {
        (u["text"], u["official_first"], u["official_last"]): u
        for u in baseline
        if u["origin"] == "subtitle"
    }
    candidates = []
    unverified = []
    for text, lo, hi in sentences(cues):
        old = prior.get((text, lo + 1, hi + 1))
        u = old or passage_anchor(
            text, lo, hi, cues, align, first, second, t1, t2, screens, same_embedded, matcher
        )
        if u:
            candidates.append(u)
        else:
            unverified.append(
                dict(
                    first_cue=lo + 1,
                    last_cue=hi + 1,
                    start_ms=cues[lo]["start_ms"],
                    end_ms=cues[hi]["end_ms"],
                    reason="source_not_corroborated",
                )
            )
    # Reserve verified authored sentences before considering alternative AAC text.
    occupied = set()
    units = []

    def add(u):
        a, b = u["word_first"], u["word_last"]
        if occupied.intersection(range(a, b + 1)):
            return False
        occupied.update(range(a, b + 1))
        units.append(dict(u))
        return True

    for u in sorted(
        candidates,
        key=lambda v: (
            v["proof"] == "matching_embedded_caption_local_speech_and_neighbors",
            v["word_first"],
        ),
    ):
        if not add(u):
            unverified.append(
                dict(
                    first_cue=u["official_first"],
                    last_cue=u["official_last"],
                    start_ms=u["start_ms"],
                    end_ms=u["end_ms"],
                    reason="overlapping_alternative",
                )
            )
    for u in baseline:
        if u["origin"] == "asr":
            add(u)
    units.sort(key=lambda u: u["word_first"])
    # A citation may span filler, but not unresolved meaningful speech.
    block = 0
    for i, u in enumerate(units):
        if i:
            prev = units[i - 1]
            gap = first[prev["word_last"] + 1 : u["word_first"]]
            if (
                any(w[0] not in {"ah", "um", "uh", "er", "the", "a", "an"} for w in gap)
                or u["start_ms"] - prev["end_ms"] > 3200
            ):
                block += 1
        u["island"] = block
    return units, unverified


def locate(query, audio):
    """Semiglobal alignment of the complete query against a substring of the audio."""
    width = len(audio) + 1
    previous = [0] * width
    trace = [bytearray(width)]
    for i, word in enumerate(query, 1):
        current = [-3 * i] + [0] * len(audio)
        moves = bytearray(width)
        for j, heard in enumerate(audio, 1):
            diagonal = previous[j - 1] + (4 if word == heard else -2)
            delete = previous[j] - 3
            insert = current[j - 1] - 3
            best = max(diagonal, delete, insert)
            current[j] = best
            moves[j] = 1 if diagonal == best else (2 if delete == best else 3)
        trace.append(moves)
        previous = current
    j = max(range(width), key=previous.__getitem__)
    pairs = []
    i = len(query)
    while i and j:
        move = trace[i][j]
        if move == 1:
            if query[i - 1] == audio[j - 1]:
                pairs.append((i - 1, j - 1))
            i -= 1
            j -= 1
        elif move == 2:
            i -= 1
        else:
            j -= 1
    return pairs[::-1]


def match(text, words, starts, lo, hi, pad=3000):
    original = match_near(text, words, starts, lo, hi, pad)
    if not original or original["precision"] >= 0.97:
        return original
    query = norm(text)
    if len(query) < 5:
        return original
    first, last = original["first"], original["last"]
    tokens = [(token, i) for i in range(first, last + 1) for token in norm(words[i][0])]
    heard = [token for token, _ in tokens]
    pairs = locate(query, heard)
    if not pairs:
        return original
    (qi, ai), (qj, aj) = pairs[0], pairs[-1]
    if qi > 1 or qj < len(query) - 2:
        return original
    a, b = tokens[ai][1], tokens[aj][1]
    if (a, b) == (first, last) or starts[a] == starts[b]:
        return original
    narrowed = [t for t, i in tokens if a <= i <= b]
    coverage, precision = compare(query, narrowed)
    if coverage < 0.82 or coverage < original["coverage"] - 1 / len(query) - 1e-9:
        return original
    if precision <= original["precision"] or (b - a) >= (last - first) - 1:
        return original
    sensitive_ok = protected(query) == protected(narrowed)
    return dict(
        coverage=coverage,
        precision=precision,
        sensitive_ok=sensitive_ok,
        first=a,
        last=b,
        start=words[a][1],
        end=words[b][2],
        edges=True,
    )


def contains(sequence, needle):
    return any(
        sequence[i : i + len(needle)] == needle for i in range(len(sequence) - len(needle) + 1)
    )


def corroborated(candidate, aligned):
    rows = aligned[candidate["official_first"] - 1 : candidate["official_last"]]
    if all(row["status"] in ("retimed", "supported") for row in rows):
        return True
    query = norm(candidate["text"])
    for row in rows:
        local = row.get("local_asr") or {}
        if (
            "text" in local
            and local["start_ms"] <= candidate["start_ms"] + 300
            and local["end_ms"] >= candidate["end_ms"] - 300
            and contains(norm(local["text"]), query)
        ):
            return True
    return False


def edge_verified(unit, prior, streams):
    q = norm(unit["text"])
    for edge, part in [("start_ms", q[:4]), ("end_ms", q[-4:])]:
        if unit[edge] == prior[edge]:
            continue
        heard = False
        for stream in streams:
            segment = [
                t
                for word, a, b, *_ in stream
                if a >= unit["start_ms"] - 300 and b <= unit["end_ms"] + 300
                for t in norm(word)
            ]
            sample = segment[:7] if edge == "start_ms" else segment[-7:]
            if contains(sample, part):
                heard = True
                break
        if not heard:
            return False
    return True


def intersects(left, right):
    return left["word_first"] <= right["word_last"] and right["word_first"] <= left["word_last"]


def verified_sources(cues, aligned, first, second, screens, embedded):
    base, unknown = sources(cues, aligned, first, second, screens, embedded)
    proposed, _ = sources(cues, aligned, first, second, screens, embedded, match)
    stable = {u["text"]: u for u in base}
    trial = {u["text"]: u for u in proposed}
    resolved = set()
    for unit in proposed:
        if (
            unit["origin"] != "subtitle"
            or unit["text"] in stable
            or not body_text(unit["text"])
            or not corroborated(unit, aligned)
        ):
            continue
        changes = []
        for i, prior in enumerate(base):
            if not intersects(unit, prior):
                continue
            shorter = trial.get(prior["text"])
            if (
                prior["origin"] != "subtitle"
                or shorter is None
                or intersects(unit, shorter)
                or shorter["word_first"] < prior["word_first"]
                or shorter["word_last"] > prior["word_last"]
                or not edge_verified(shorter, prior, (first, second))
            ):
                break
            changes.append((i, shorter))
        else:
            for i, shorter in changes:
                base[i] = dict(shorter)
            base.append(dict(unit))
            resolved.add((unit["official_first"], unit["official_last"]))
    base.sort(key=lambda v: v["word_first"])
    island = 0
    for i, unit in enumerate(base):
        if i:
            prev = base[i - 1]
            if intersects(prev, unit):
                raise ValueError("Overlapping claims")
            gap = first[prev["word_last"] + 1 : unit["word_first"]]
            if unit["start_ms"] - prev["end_ms"] > 3200 or any(
                w[0] not in {"ah", "um", "uh", "er", "the", "a", "an"} for w in gap
            ):
                island += 1
        unit["island"] = island
    # Only dismiss a review interval when the original cue range held precisely one sentence.
    from collections import Counter

    ranges = Counter((lo + 1, hi + 1) for _, lo, hi in sentences(cues))
    return base, [
        right_word
        for right_word in unknown
        if (right_word["first_cue"], right_word["last_cue"]) not in resolved
        or ranges[right_word["first_cue"], right_word["last_cue"]] > 1
    ]
