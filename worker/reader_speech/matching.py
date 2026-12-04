"""Corroborate authored sentences against local timed speech on the original clock."""

import bisect
import re
from difflib import SequenceMatcher

from .lexical import sentence_slices

SENSITIVE = set(
    (
        "no not never without except before after less more greater lower "
        "higher left right up down "
        "increase decrease increases decreases positive negative clockwise counterclockwise "
        "above below false true first last same different only outside inside upward downward "
        "inward outward halve double half quarter percent percentage"
    ).split()
)
DIGITS = dict(
    zip(
        (
            "zero one two three four five six seven eight nine ten eleven "
            "twelve thirteen fourteen fifteen sixteen seventeen eighteen "
            "nineteen twenty thirty forty fifty sixty seventy eighty ninety"
        ).split(),
        list(map(str, range(21))) + list(map(str, range(30, 100, 10))),
        strict=True,
    )
)
LEX = re.compile(r"[+-]?\d+(?:[./]\d+)*%?|[a-z]+(?:'[a-z]+)?|[=<>≤≥±×÷]", re.I)


def norm(text):
    text = (
        text.lower()
        .replace("’", "'")
        .replace("can't", "can not")
        .replace("cannot", "can not")
        .replace("n't", " not")
    )
    text = text.replace("'re", " are").replace("'ll", " will").replace("'ve", " have")
    return [DIGITS.get(w, w) for w in LEX.findall(text)]


def protected(words):
    return [w for w in words if w in SENSITIVE or re.search(r"\d|[=<>≤≥±×÷]", w)]


def compare(query, heard):
    pairs = SequenceMatcher(None, query, heard, autojunk=False).get_matching_blocks()
    total = sum(b.size for b in pairs)
    return total / max(1, len(query)), total / max(1, len(heard))


def around(words, starts, a, b, pad=1):
    left = bisect.bisect_left(starts, a - pad)
    right = bisect.bisect_right(starts, b + pad)
    return left, right


def match_near(text, words, starts, lo, hi, pad=3000):
    q = norm(text)
    a, b = around(words, starts, lo, hi, pad)
    tokens = []
    for i in range(a, b):
        for w in norm(words[i][0]):
            tokens.append((w, i))
    if not q or not tokens:
        return None
    raw = [w for w, _ in tokens]
    matches = [
        m for m in SequenceMatcher(None, q, raw, autojunk=False).get_matching_blocks() if m.size
    ]
    if not matches:
        return None
    x, y = matches[0].b, matches[-1].b + matches[-1].size
    heard = raw[x:y]
    coverage, precision = compare(q, heard)
    first, last = tokens[x][1], tokens[y - 1][1]
    return dict(
        coverage=coverage,
        precision=precision,
        sensitive_ok=protected(q) == protected(heard),
        first=first,
        last=last,
        start=words[first][1],
        end=words[last][2],
        edges=matches[0].a <= 1 and matches[-1].a + matches[-1].size >= len(q) - 1,
    )


def contiguous(hit, words):
    return all(words[i + 1][1] - words[i][2] <= 2300 for i in range(hit["first"], hit["last"]))


def sentences(cues):
    text = " ".join(c["text"] for c in cues)
    after = []
    pos = 0
    for c in cues:
        pos += len(c["text"])
        after.append(pos)
        pos += 1
    for a, b in sentence_slices(text):
        while a < b and text[a].isspace():
            a += 1
        if a < b:
            yield text[a:b], bisect.bisect_right(after, a), bisect.bisect_left(after, b)


def accepted(hit, quality):
    return (
        hit
        and hit["sensitive_ok"]
        and hit["edges"]
        and min(hit["coverage"], hit["precision"]) >= quality
    )


def recover(cues, aligned, first, second, visual_tokens, matcher=match_near):
    times1 = [w[1] for w in first]
    times2 = [w[1] for w in second]
    occupied = set()
    anchors = []
    review = []
    for text, lo, hi in sentences(cues):
        subset = aligned[lo : hi + 1]
        known = all(right_word["status"] != "unverified" for right_word in subset)
        sequential = all(
            y["start_ms"] >= x["start_ms"] and y["start_ms"] - x["end_ms"] <= 3000
            for x, y in zip(subset, subset[1:], strict=False)
        )
        a, b = subset[0]["start_ms"], subset[-1]["end_ms"]
        if not sequential or b - a > max(15000, 1000 * len(norm(text))):
            known = False
            a, b = cues[lo]["start_ms"], cues[hi]["end_ms"]
        if not known:
            a, b = cues[lo]["start_ms"], cues[hi]["end_ms"]
        h1 = matcher(text, first, times1, a, b)
        h2 = matcher(text, second, times2, a, b)
        good = accepted(h1, 0.85) or accepted(h2, 0.85)
        if (
            (not known and not good)
            or not h1
            or (not h1["edges"] and not accepted(h2, 0.88))
            or h1["coverage"] < 0.58
            or not contiguous(h1, first)
        ):
            review.append(
                dict(
                    first_cue=lo + 1,
                    last_cue=hi + 1,
                    start_ms=cues[lo]["start_ms"],
                    end_ms=cues[hi]["end_ms"],
                    reason="caption_sentence_not_confirmed",
                )
            )
            continue
        # Accepted original alignment can span cue edges. Its sentence still needs local AAC
        # anchors.
        left_word, right_word = h1["first"], h1["last"]
        if any(i in occupied for i in range(left_word, right_word + 1)):
            review.append(
                dict(
                    first_cue=lo + 1,
                    last_cue=hi + 1,
                    start_ms=a,
                    end_ms=b,
                    reason="overlapping_speech_anchor",
                )
            )
            continue
        if not known and protected(norm(text)) and not (accepted(h1, 0.85) or accepted(h2, 0.85)):
            continue
        occupied.update(range(left_word, right_word + 1))
        anchors.append(
            dict(
                text=text,
                start_ms=first[left_word][1],
                end_ms=first[right_word][2],
                word_first=left_word,
                word_last=right_word,
                official_first=lo + 1,
                official_last=hi + 1,
                origin="subtitle",
                proof="aligned_caption_and_local_aac"
                if known
                else "sentence_caption_aac_agreement",
            )
        )

    # Dense runs without an eligible subtitle use literal, chronologically ordered AAC words.
    def handle(left_word, right_word):
        text = " ".join(w[0] for w in first[left_word : right_word + 1])
        a, b = first[left_word][1], first[right_word][2]
        if right_word - left_word + 1 < 6 or b - a > 20000:
            return
        words = norm(text)
        h2 = matcher(text, second, times2, a, b, 1200)
        if (
            not accepted(h2, 0.88)
            or not contiguous(h2, second)
            or abs(h2["start"] - a) > 1100
            or abs(h2["end"] - b) > 1100
        ):
            return
        critical = protected(words)
        if critical:
            [c["text"] for c in cues if c["start_ms"] < b + 1200 and c["end_ms"] > a - 1200]
            # Numeric, direction and negation require independently placed text as well.
            text_support = matcher(
                text,
                [[t, cs["start_ms"], cs["end_ms"], 0] for cs in cues for t in norm(cs["text"])],
                [cs["start_ms"] for cs in cues for _ in norm(cs["text"])],
                a,
                b,
                6000,
            )
            subtitle_ok = (
                text_support and text_support["sensitive_ok"] and text_support["coverage"] >= 0.82
            )
            ocr_ok = any(
                abs(t - (a + b) // 2) <= 8500
                and protected(norm(v)) == critical
                and compare(words, norm(v))[0] >= 0.76
                for t, v in visual_tokens
            )
            if not subtitle_ok and not ocr_ok:
                return
        occupied.update(range(left_word, right_word + 1))
        anchors.append(
            dict(
                text=text,
                start_ms=a,
                end_ms=b,
                word_first=left_word,
                word_last=right_word,
                origin="asr",
                proof="two_aac_windows_plus_text_for_sensitive_words"
                if critical
                else "two_shifted_aac_windows",
            )
        )

    pending = []
    for i, w in enumerate(first):
        split = i in occupied or (
            pending and (w[1] - first[pending[-1]][2] >= 570 or w[1] - first[pending[0]][1] > 14500)
        )
        if split and pending:
            handle(pending[0], pending[-1])
            pending = []
        if i not in occupied:
            pending.append(i)
    if pending:
        handle(pending[0], pending[-1])
    anchors.sort(key=lambda c: c["word_first"])
    # Every uncovered spoken content word / long pause creates an unbridgeable boundary.
    block = 0
    prev = None
    for u in anchors:
        if prev:
            unrepresented = first[prev["word_last"] + 1 : u["word_first"]]
            if (
                any(w[0] not in {"um", "uh", "ah"} for w in unrepresented)
                or u["start_ms"] - prev["end_ms"] > 3000
            ):
                block += 1
        u["island"] = block
        prev = u
    return anchors, review
