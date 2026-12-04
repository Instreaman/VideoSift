"""Restore complete negative conditions at adjacent citation boundaries from a published cue
and two timed audio readings."""

import re
from bisect import bisect_left

NUM = dict(
    zip("zero one two three four five six seven eight nine".split(), "0123456789", strict=False)
)
TOKEN = re.compile(r"[a-z]+|\d+", re.I)
IF = re.compile(
    r"^(?:in other words,?\s+)?(?:if|unless|when|provided that|in the event that)\b", re.I
)
NEG = re.compile(r"\b(?:no|cannot|can not|never|unable|impossible|does not exist)\b", re.I)
BRANCH = re.compile(
    (
        r"^(?:if|unless|when|otherwise|alternatively|the other alternative|in (?:this|the "
        r"other) case)\b"
    ),
    re.I,
)
NUM_LIST = re.compile(r"\(\s*([0-9](?:\s*,\s*[0-9]){1,4})\s*\)")
STOP = set(
    (
        "if unless when the and for this that these those then there which could would "
        "should only does will with from word words have were been they their other "
        "turns given into about than means also either left right"
    ).split()
)


def tokens(s):
    s = re.sub(r"\b([0-9])['’]s\b", r"\1", s.lower())
    s = re.sub(r"\b(zeros|zeroes)\b", "0", s)
    s = re.sub(r"\b(left|right)hand\b", r"\1 hand", s)
    s = re.sub(r"(?<=\d)\.(?=\d)", " point ", s)
    s = re.sub(r"-(?=\s*\d)|(?<=\d)\s*-\s*", " minus ", s)
    for mark, spoken in (
        ("≠", "unequal to"),
        ("≤", "less than or equal to"),
        ("≥", "greater than or equal to"),
        ("−", "minus"),
        ("+", "plus"),
        ("×", "times"),
        ("*", "times"),
        ("/", "divided by"),
        ("^", "to the power of"),
        ("=", "equals"),
        ("<", "less than"),
        (">", "greater than"),
        ("%", "percent"),
        ("$", "dollars"),
        ("€", "euros"),
        ("£", "pounds"),
        ("&", "and"),
    ):
        s = s.replace(mark, " " + spoken + " ")
    return [NUM.get(v, v) for v in TOKEN.findall(s)]


def readings(voice, start, end):
    a = bisect_left(voice.t, start - 1150)
    b = bisect_left(voice.t, end + 1150)
    return [(tok, w[1], w[2]) for w in voice.ws[a:b] for tok in tokens(w[0])]


def numeric_join(text):
    m = NUM_LIST.search(text)
    if not m:
        return None
    values = tuple(re.findall(r"\d", m[1]))
    # Packed ASR digits are ambiguous. Use the source's independently spoken
    # arithmetic explanation to qualify the tuple before accepting segmentation.
    if len(values) != 3 or not re.search(r"\bbecause\b", text, re.I):
        return None
    after = tokens(re.split(r"\bbecause\b", text, flags=re.I)[-1])
    pattern = r"(\d) is (equal|unequal|not equal) to (\d) (plus|minus|times) (\d)"
    eq = re.fullmatch(pattern, " ".join(after))
    if not eq or (eq[3], eq[5], eq[1]) != values:
        return None
    x, y, z = map(int, values)
    result = {"plus": x + y, "minus": x - y, "times": x * y}[eq[4]]
    if (result == z) != (eq[2] == "equal"):
        return None
    return "".join(values), list(values)


def compare(text, start, end, voices):
    remainder = NUM_LIST.sub("", text)
    if re.search(r"[^a-zA-Z0-9\s,.?!;'’“”\"\-−+×≠≤≥=*/^<>]", remainder) or re.search(
        r"\d\s*,\s*\d|\b[a-z]-[a-z]\b|\s-\s*[a-z]", remainder, re.I
    ):
        return None
    want = tokens(text)
    if not 9 <= len(want) <= 74 or len(voices) != 2:
        return None
    group = numeric_join(text)
    matches = []
    for voice in voices:
        seq = readings(voice, start, end)
        if group:
            packed, expanded = group
            seq = [(token, a, b) for t, a, b in seq for token in (expanded if t == packed else [t])]
        stream = [x[0] for x in seq]
        offsets = [i for i in range(len(seq) - len(want) + 1) if stream[i : i + len(want)] == want]
        if len(offsets) != 1:
            return None
        k = offsets[0]
        matches.append(seq[k : k + len(want)])
    if max(abs(a[1] - b[1]) for a, b in zip(*matches, strict=False)) > 650:
        return None
    return matches


def shared(text1, text2):
    def content(s):
        return {t for t in tokens(s) if len(t) > 3 and t not in STOP}

    return bool(content(text1) & content(text2))


def cues_in_gap(cues, a, b):
    near = [c for c in cues if c["end_ms"] >= a - 4000 and c["start_ms"] <= b + 750]
    for i, c in enumerate(near):
        if not IF.search(c["text"].strip()):
            continue
        group = []
        for row in near[i : i + 8]:
            if group and row["start_ms"] - group[-1]["end_ms"] > 650:
                break
            group.append(row)
            if re.search(r"[.!?]$", row["text"].strip()):
                text = " ".join(q["text"].strip() for q in group)
                if NEG.search(text) and text.endswith("."):
                    yield text, c["start_ms"], row["end_ms"]
                break


def events(units, cards, voices, cues):
    known = {q["text"]: q for q in units}
    rows = []
    for card in cards:
        src = card.get("_sources", [])
        if len(src) != 1:
            continue
        row = src[0]
        lines = card["text"].splitlines()
        if not lines:
            continue
        rows.append((row["start_ms"], row["end_ms"], card, lines))
    proposals = []
    rows.sort(key=lambda q: (q[0], q[1]))
    for left, right in zip(rows, rows[1:], strict=False):
        lo, hi = left[1], right[0]
        if not 900 < hi - lo <= 24000:
            continue
        last, first = left[3][-1], right[3][0]
        for sentence, a, b in cues_in_gap(cues, lo, hi):
            if b < lo or b > hi + 600 or abs(b - hi) > 1150:
                continue
            readings_ = compare(sentence, a, b, voices)
            if not readings_:
                continue
            words = tokens(sentence)
            end_left = tokens(last)
            head = 3 if words[:3] == ["in", "other", "words"] and end_left[:3] != words[:3] else 0
            partial = (
                2 <= len(end_left) < len(words) - head
                and words[head : head + len(end_left)] == end_left
                and not re.search(r"[.!?]$", last.strip())
            )
            if partial:
                if not shared(sentence, first) and not shared(sentence, " ".join(left[3][-4:-1])):
                    continue
                cut = head + len(end_left)
                heads = [
                    u
                    for u in units
                    if abs(u["end_ms"] - lo) < 160 and tokens(u["text"]) == words[:cut]
                ]
                if len(heads) != 1:
                    continue
                # Match the published, unmodified suffix to the timed words.
                suffix = None
                for m in re.finditer(r"(?<!\w)[a-z0-9]", sentence, re.I):
                    if tokens(sentence[m.start() :]) == words[cut:]:
                        suffix = sentence[m.start() :]
                        break
                if not suffix:
                    continue
                card = left[2]
                old = last
                new = sentence
                previous = heads[0]
                lead = [previous]
            else:
                if (
                    not BRANCH.search(first)
                    or not shared(sentence, first)
                    or not shared(sentence, " ".join(left[3][-6:]))
                ):
                    continue
                if abs(a - lo) > 900 or first not in known:
                    continue
                card = right[2]
                old = first
                new = sentence + "\n" + old
                suffix = sentence
                cut = 0
                lead = [known[first]]
            actual_lo = max(lo, min(v[cut][1] for v in readings_))
            actual_hi = min(hi, max(v[-1][2] for v in readings_))
            if (
                actual_lo >= actual_hi
                or actual_lo - min(v[cut][1] for v in readings_) > 190
                or max(v[-1][2] for v in readings_) - actual_hi > 190
            ):
                continue
            unit = dict(
                text=suffix,
                start_ms=actual_lo,
                end_ms=actual_hi,
                proof="published_sentence_exactly_confirmed_on_both_word_clocks",
                cue_interval_ms=[a, b],
            )
            proposals.append(
                dict(
                    kind="restored_condition",
                    card=card["knowledge_item_id"],
                    old_text=old,
                    new_text=new,
                    anchor=unit,
                    units=[*lead, unit],
                    spans=[dict(start_ms=actual_lo, end_ms=actual_hi, role="missing condition")],
                    picture_units=[],
                    require_picture=False,
                )
            )
            break
    return proposals
