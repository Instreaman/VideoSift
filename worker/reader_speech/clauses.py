"""Recover spoken clauses without inventing unspoken operators."""

import bisect
import re
from difflib import SequenceMatcher

from .matching import DIGITS, SENSITIVE, sentences

UNSUPPORTED = re.compile(
    r"[-−–^=+×÷*<>≤≥±≈√∑∫∂²³()\[\]{}\\]|(?<![0-9])/(?![0-9])|(?<![0-9])/|/(?![0-9])"
)

LEX = re.compile(
    r"\d+/\d+|\d+(?:\.\d+)?(?:st|nd|rd|th)\b|\d+(?:\.\d+)?|[a-z]+|[%+=*/<>−×÷²³]", re.I
)
ORD = {
    "half": 2,
    "halves": 2,
    "third": 3,
    "fourth": 4,
    "quarter": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
    "hundredth": 100,
    "thousandth": 1000,
}
ORD.update({k + "s": v for k, v in list(ORD.items()) if k not in ("half", "halves")})
OPS = {
    "plus",
    "minus",
    "times",
    "over",
    "divided",
    "squared",
    "cubed",
    "percent",
    "equals",
    "negative",
    "positive",
}
SYMBOLS = {
    "%": "percent",
    "+": "plus",
    "*": "times",
    "×": "times",
    "−": "minus",
    "÷": "divided",
    "=": "equals",
    "²": "squared",
    "³": "cubed",
}
SPLIT = re.compile(r"[,;:—]")
DEPENDENT = re.compile(
    r"\b(?:if|unless|given that|on condition|provided that|when|except|only if)\b", re.I
)
VERB = re.compile(
    r"\b(?:is|are|was|were|has|have|had|do|does|did|can|will|must|"
    r"should|equals?|works?|[a-z]{3,}ed|(?:we|they|you) [a-z]{3,})\b|"
    r"\b[a-z]+'(?:ve|re|s)\b",
    re.I,
)


def basic(text):
    t = (
        text.lower()
        .replace("’", "'")
        .replace("n't", " not")
        .replace("'s", " is")
        .replace("'ve", " have")
        .replace("'re", " are")
        .replace("'ll", " will")
        .replace("'m", " am")
    )
    return [SYMBOLS.get(v, DIGITS.get(v, v)) for v in LEX.findall(t)]


def canonical(items):
    result = []
    i = 0
    while i < len(items):
        token, a, b = items[i]
        denominator = 0
        if i + 1 < len(items) and token.isdigit():
            following = items[i + 1][0]
            ordinal = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", following)
            denominator = ORD.get(following, 0) or (int(ordinal[1]) if ordinal else 0)
        if denominator:
            result.append((f"{token}/{denominator}", a, items[i + 1][2]))
            i += 2
        else:
            result.append((token, a, b))
            i += 1
    return result


def tokens(text):
    return [t for t, _, _ in canonical([(w, 0, 0) for w in basic(text)])]


def protected(words):
    return [
        w
        for w in words
        if re.search(r"\d", w) or w in OPS or w in SENSITIVE or w in ("<", ">", "/")
    ]


def stream(words):
    return canonical([(t, i, i) for i, v in enumerate(words) for t in basic(v[0])])


def contains(seq, q):
    return any(seq[i : i + len(q)] == q for i in range(len(seq) - len(q) + 1))


def add_candidate(text, lo, hi, cues, align, first, second, axes, indexes, occupied):
    if UNSUPPORTED.search(text):
        return None
    q = tokens(text)
    if (
        len(q) < 5
        or not VERB.search(text)
        or not any(re.search(r"\d", w) or w in ("not", "never") for w in q)
    ):
        return None
    left = cues[lo]["start_ms"]
    right = cues[hi]["end_ms"]
    if right - left > 35000:
        return None
    first_axis, second_axis = axes
    il = bisect.bisect_left(indexes[0], left - 1600)
    ir = bisect.bisect_right(indexes[0], right + 1600)
    pool = first_axis[il:ir]
    words = [t for t, a, b in pool]
    if not words:
        return None
    blocks = [
        m for m in SequenceMatcher(None, q, words, autojunk=False).get_matching_blocks() if m.size
    ]
    if not blocks or blocks[0].a > 1 or blocks[-1].a + blocks[-1].size < len(q) - 1:
        return None
    p0 = blocks[0].b
    p1 = blocks[-1].b + blocks[-1].size - 1
    a, b = pool[p0][1], pool[p1][2]
    if occupied.intersection(range(a, b + 1)) or any(
        first[j + 1][1] - first[j][2] > 1350 for j in range(a, b)
    ):
        return None
    src = " ".join(v[0] for v in first[a : b + 1])
    heard = tokens(src)
    start, end = first[a][1], first[b][2]
    if end - start > 16000 or start > right or end < left or protected(heard) != protected(q):
        return None
    if SequenceMatcher(None, q, heard, autojunk=False).ratio() < 0.86:
        return None
    i2 = bisect.bisect_left(indexes[1], start - 550)
    j2 = bisect.bisect_right(indexes[1], end + 550)
    match2 = contains([w for w, _, _ in second_axis[i2:j2]], heard)
    local = next(
        (
            row.get("local_asr")
            for row in align[lo : hi + 1]
            if row.get("local_asr")
            and row["local_asr"]["start_ms"] <= start + 250
            and row["local_asr"]["end_ms"] >= end - 250
            and contains(tokens(row["local_asr"]["text"]), heard)
        ),
        None,
    )
    if not (match2 or local):
        return None
    if q == heard:
        content = text
        origin = "subtitle"
    else:
        content = re.sub(r"(?<=[a-z])(?=\d)", " ", src, flags=re.I)
        origin = "asr"
    return dict(
        text=content,
        start_ms=start,
        end_ms=end,
        word_first=a,
        word_last=b,
        official_first=lo + 1,
        official_last=hi + 1,
        origin=origin,
        proof="original_aac_clause_agreement_with_authored_numbers_and_polarity",
        corroborator="shifted_aac" if match2 else "cropped_aac",
        candidate_clause=text,
        recorded_aac_words=src,
        canonical_exact=q == heard,
    )


def recover_units(units, unknown, cues, align, first, second, embedded):
    if not embedded:
        return units, unknown
    occupied = {i for u in units for i in range(u["word_first"], u["word_last"] + 1)}
    axes = (stream(first), stream(second))
    indices = ([first[a][1] for _, a, _ in axes[0]], [second[a][1] for _, a, _ in axes[1]])
    listed = {(r["first_cue"], r["last_cue"]) for r in unknown}
    for text, lo, hi in sentences(cues):
        if (lo + 1, hi + 1) not in listed:
            continue
        pieces = [text]
        if not DEPENDENT.search(text):
            pieces.extend(s.strip() for s in SPLIT.split(text) if s.strip() != text and s.strip())
        for piece in pieces:
            u = add_candidate(piece, lo, hi, cues, align, first, second, axes, indices, occupied)
            if u:
                units.append(u)
                occupied.update(range(u["word_first"], u["word_last"] + 1))
                if piece == text:
                    break
    units.sort(key=lambda u: u["word_first"])
    island = 0
    for i, u in enumerate(units):
        if i:
            prev = units[i - 1]
            gap = first[prev["word_last"] + 1 : u["word_first"]]
            if u["start_ms"] - prev["end_ms"] > 3200 or any(
                v[0] not in {"ah", "um", "uh", "er", "the", "a", "an"} for v in gap
            ):
                island += 1
        u["island"] = island
    return units, unknown
