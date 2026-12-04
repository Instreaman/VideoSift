"""Restore continuous contrastive speech supported by independent crop positions."""

import re
from difflib import SequenceMatcher

from .clauses import VERB

FUNCTION = {"a", "an", "the", "to", "in", "on", "of", "at"}
RELATION = re.compile(
    r"\b(if|unless|without|except|because|therefore|implies?|means?|"
    r"measur\w*|observ\w*|increas\w*|decreas\w*|result\w* in|leads? to|"
    r"depends? on|caus\w*)\b",
    re.I,
)
INCOMPLETE = {
    "the",
    "a",
    "an",
    "if",
    "which",
    "but",
    "and",
    "or",
    "to",
    "of",
    "for",
    "that",
    "this",
    "is",
    "then",
    "by",
    "so",
    "with",
    "can",
    "would",
    "could",
}
FILLER = {"ah", "um", "uh", "er", "the", "a", "an"}


def token(word):
    return word[0].casefold().strip(".,?:;!")


def equivalent(source, other):
    if source == other:
        return True
    differences = [
        (source[i:j], other[a:b])
        for tag, i, j, a, b in SequenceMatcher(None, source, other, autojunk=False).get_opcodes()
        if tag != "equal"
    ]
    return len(differences) == 1 and all(len(v) == 1 and v[0] in FUNCTION for v in differences[0])


def islandize(units, first):
    units = sorted((dict(u) for u in units), key=lambda u: u["word_first"])
    island = 0
    for i, v in enumerate(units):
        if i:
            prev = units[i - 1]
            if v["word_first"] <= prev["word_last"]:
                raise ValueError("Overlap with an existing claim")
            if v["start_ms"] - prev["end_ms"] > 3200 or any(
                token(w) not in FILLER for w in first[prev["word_last"] + 1 : v["word_first"]]
            ):
                island += 1
        v["island"] = island
    return units


def trim_to(stream, lo, hi, tolerance=0):
    return [w for w in stream if lo - tolerance <= (w[1] + w[2]) / 2 < hi + tolerance]


def additions(units, first, second, windows):
    occupied = {i for u in units for i in range(u["word_first"], u["word_last"] + 1)}
    gaps = []
    for i, w in enumerate(first):
        if i in occupied:
            continue
        if not gaps or (gaps[-1][-1] != i - 1 or w[1] - first[i - 1][2] > 650):
            gaps.append([])
        gaps[-1].append(i)
    candidates = {}
    for gap in gaps:
        for window, source in windows.items():
            local = source["words"]
            if not local:
                continue
            # Local redecodes are bounded by independent crop windows; never manufacture a sentence.
            indexes = [
                i
                for i in gap
                if local[0][1] - 80 <= (first[i][1] + first[i][2]) / 2 <= local[-1][2] + 80
            ]
            if len(indexes) < 10 or len(indexes) > 60:
                continue
            a, b = indexes[0], indexes[-1]
            start, end = first[a][1], first[b][2]
            if not 2800 <= end - start <= 16000:
                continue
            main = [token(w) for w in first[a : b + 1]]
            ref = [token(w) for w in trim_to(local, start, end, 60)]
            alt = [token(w) for w in trim_to(second, start, end, 60)]

            # Time boundaries may bisect a stop word. Ignore one surplus edge token in the
            # comparator only.
            def agrees(seq, main=main):
                options = [seq]
                if len(seq) == len(main) + 1:
                    options.extend((seq[1:], seq[:-1]))
                return any(equivalent(main, v) for v in options)

            if not (agrees(alt) and agrees(ref) and (main == alt or main == ref)):
                continue
            text = " ".join(w[0] for w in first[a : b + 1])
            if (
                main[0] in {"which", "whose", "because", "or", "and", "that"}
                or main[-1] in INCOMPLETE
            ):
                continue
            if not RELATION.search(text) or not VERB.search(text):
                continue
            if len(set(main)) / len(main) < 0.46 or any(
                x == y == z for x, y, z in zip(main, main[1:], main[2:], strict=False)
            ):
                continue
            candidates[a, b] = dict(
                text=text,
                start_ms=start,
                end_ms=end,
                word_first=a,
                word_last=b,
                origin="asr",
                proof="three_time_overlapping_aac_excerpt",
                local_window=window,
                original_words=text,
                shifted_words=" ".join(alt),
                local_words=" ".join(ref),
                source_kind="literal_excerpt",
            )
    accepted = []
    for candidate in sorted(
        candidates.values(), key=lambda q: (q["word_first"] - q["word_last"], q["word_first"])
    ):
        a, b = candidate["word_first"], candidate["word_last"]
        if not occupied.intersection(range(a, b + 1)):
            accepted.append(candidate)
            occupied.update(range(a, b + 1))
    return accepted


MARK = re.compile(
    r"\b(?:unlike|whereas|instead|rather|actually|contrary|however|but|"
    r"except|not|never|different|versus)\b"
)
OPENS = {
    "the",
    "this",
    "these",
    "that",
    "those",
    "i",
    "i'm",
    "we",
    "we're",
    "they",
    "he",
    "she",
    "it",
    "it's",
    "what",
    "how",
    "so",
    "then",
    "actually",
    "however",
    "but",
    "therefore",
}
SUBJECT = {"i", "we", "they", "he", "she", "it", "it's", "we're", "i'm"}
STOP = {
    "a",
    "an",
    "the",
    "to",
    "of",
    "at",
    "for",
    "with",
    "but",
    "if",
    "and",
    "or",
    "its",
    "our",
    "on",
    "from",
    "in",
}


def get(w):
    return w[0].casefold().strip(".,;!?:")


def words(rows):
    return [get(w) for w in rows]


def nearby(stream, start, end):
    return [w for w in stream if start - 180 <= (w[1] + w[2]) / 2 <= end + 180]


def ideas(group):
    chunks = []
    prev = None
    for i, w in enumerate(group):
        t = get(w)
        if i == 0 or (
            (w[1] - prev[2] >= 280 and t in OPENS)
            or (t == "and" and i + 1 < len(group) and get(group[i + 1]) in SUBJECT)
            or (w[1] - prev[2] > 1100)
        ):
            chunks.append([])
        chunks[-1].append(w)
        prev = w
    return chunks


def contrast_units(clip, first, second):
    gap = clip["gap"]
    a, b = gap["start_ms"], gap["end_ms"]
    L, R = [q["words"] for q in clip["decodes"]]
    chunks = []
    for m in SequenceMatcher(None, words(L), words(R), autojunk=False).get_matching_blocks():
        run = []
        for lo, ri in zip(L[m.a : m.a + m.size], R[m.b : m.b + m.size], strict=False):
            center = (lo[1] + lo[2]) / 2
            if a <= center <= b and max(abs(lo[k] - ri[k]) for k in (1, 2)) < 520:
                run.append(lo)
            elif run:
                chunks.extend([ideas(run)])
                run = []
        if run:
            chunks.append(ideas(run))
    out = []
    for parts in chunks:
        for i, base in enumerate(parts):
            tags = {w for w in words(base) if MARK.fullmatch(w)}
            if not tags:
                continue
            if not all(
                tags.intersection(words(nearby(axis, base[0][1], base[-1][2])))
                for axis in (first, second)
            ):
                continue
            context = list(base)
            if (
                i
                and parts[i - 1][-1][2] >= base[0][1] - 950
                and base[0][1] - parts[i - 1][0][1] <= 8000
                and words(parts[i - 1])[0] in OPENS
            ):
                context = parts[i - 1] + context
            if (
                i + 1 < len(parts)
                and 0 <= parts[i + 1][0][1] - base[-1][2] <= 950
                and parts[i + 1][-1][2] - base[-1][2] <= 14000
            ):
                context += parts[i + 1]
            ww = words(context)
            start, end = context[0][1], context[-1][2]
            if not 9 <= len(ww) <= 100 or not 2500 <= end - start <= 28000 or ww[-1] in STOP:
                continue
            if len(set(ww)) / len(ww) < 0.40 or not VERB.search(" ".join(ww)):
                continue
            # Two token-identical high-resolution decodes plus overlapping independent chunk
            # boundaries.
            if (
                min(
                    SequenceMatcher(
                        None, ww, words(nearby(axis, start, end)), autojunk=False
                    ).ratio()
                    for axis in (first, second)
                )
                < 0.83
            ):
                continue
            ix = [
                j
                for j in range(gap["first_word"], gap["last_word"] + 1)
                if start - 180 <= (first[j][1] + first[j][2]) / 2 <= end + 180
            ]
            if not ix:
                continue
            out.append(
                dict(
                    text=" ".join(ww),
                    start_ms=start,
                    end_ms=end,
                    word_first=ix[0],
                    word_last=ix[-1],
                    origin="asr",
                    proof="paired_token_timed_contrast_and_two_shifted_original_decodes",
                    markers=sorted(tags),
                    local_clip_starts=[q["clip"][0] for q in clip["decodes"]],
                    high_resolution_words=context,
                )
            )
    return out
