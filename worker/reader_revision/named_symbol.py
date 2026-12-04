"""Identify single spoken letters corroborated by audio and an independent naming observation."""

import re
from bisect import bisect_left

WORDS = re.compile(r"[a-z]+(?:['’][a-z]+)?|[0-9]+", re.I)
LETTER = re.compile(r"[b-hj-z]", re.I)
PREPOSITIONS = {"at", "by", "for", "from", "in", "of", "on", "to", "with"}
COMMON = set(
    (
        "a an and any are around at back before being "
        "but by called course do does during each even "
        "example following for from get getting going "
        "have here how if in into is it its just let "
        "look may more need next not now often on one "
        "only or our out part rather really said same "
        "say says see so some still such take talk "
        "talking than that the their them then there "
        "therefore these they thing this those to use "
        "used using very was way we well were what "
        "when where whether which will with would you "
        "your"
    ).split()
)
BREAK = re.compile(
    r"\b(?:switch(?:ing)? (?:to|topics)|another "
    r"(?:case|example|system|specimen)|different "
    r"(?:object|case|example|specimen)|unrelated|"
    r"forget that)\b",
    re.I,
)


def pieces(text):
    return [(m.group().lower().replace("’", "'"), m.start(), m.end()) for m in WORDS.finditer(text)]


def stem(word):
    if len(word) > 5 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def label_positions(text):
    parts = pieces(text)
    tokens = [p[0] for p in parts]
    for i in range(3, len(parts) - 3):
        label, a, b = parts[i]
        if not LETTER.fullmatch(label) or tokens[i - 1] not in PREPOSITIONS:
            continue
        governor = stem(tokens[i - 2])
        if len(governor) < 4 or governor in COMMON:
            continue
        if (a and text[a - 1] in "_/-") or (b < len(text) and text[b] in "_/-"):
            continue
        phrases = {
            tuple(tokens[n : n + 2])
            for n in range(max(0, i - 13), i - 3)
            if all(
                len(t) >= 3 and t.isalpha() and t not in COMMON and t != governor
                for t in tokens[n : n + 2]
            )
        }
        if phrases:
            yield dict(
                letter=label,
                spelling=text[a:b],
                offset=(a, b),
                i=i,
                words=tokens,
                governor=(governor, tokens[i - 1]),
                objects=phrases,
            )


def recording_letter(voice, slot, u):
    low = max(0, bisect_left(voice.t, u["start_ms"] - 800) - 1)
    high = bisect_left(voice.t, u["end_ms"] + 800)
    data = [(w, s, e) for word, s, e, *_ in voice.ws[low:high] for w, _, _ in pieces(word)]
    i = slot["i"]
    left, right = slot["words"][i - 3 : i], slot["words"][i + 1 : i + 4]
    found = [
        data[j]
        for j in range(3, len(data) - 3)
        if LETTER.fullmatch(data[j][0])
        and [t[0] for t in data[j - 3 : j]] == left
        and [t[0] for t in data[j + 1 : j + 4]] == right
    ]
    return found[0] if len(found) == 1 else None


def supported(slot, unit, voices):
    a, b = (recording_letter(voice, slot, unit) for voice in voices)
    if a and b and a[0] == b[0] and max(abs(a[1] - b[1]), abs(a[2] - b[2])) <= 320:
        return (a[0], min(a[1], b[1]), max(a[2], b[2]))
    return None


def events(units, cards, voices):
    if len(voices) != 2:
        return []
    rows = sorted(units, key=lambda u: u["start_ms"])
    candidates = [(u, s) for u in rows for s in label_positions(u["text"])]
    result = []
    for unit, slot in candidates:
        primary = supported(slot, unit, voices)
        if not primary or primary[0] == slot["letter"]:
            continue
        peers = []
        for other, alternative in candidates:
            gap = other["start_ms"] - unit["end_ms"]
            if (
                not 0 <= gap <= 65000
                or slot["governor"] != alternative["governor"]
                or alternative["letter"] != primary[0]
            ):
                continue
            if not slot["objects"] & alternative["objects"] or any(
                BREAK.search(w["text"])
                for w in rows
                if unit["end_ms"] <= w["start_ms"] <= other["start_ms"]
            ):
                continue
            secondary = supported(alternative, other, voices)
            if secondary and secondary[0] == primary[0]:
                peers.append((other, alternative, secondary))
        if not peers:
            continue
        other, alternative, secondary = peers[0]
        for card in cards:
            for line in card["text"].splitlines():
                if not line or card["text"].splitlines().count(line) != 1 or line != unit["text"]:
                    continue
                a, b = slot["offset"]
                new = alternative["spelling"]
                sentence = line[:a] + new + line[b:]
                sentence += (
                    f" The caption prints “{slot['spelling']}” at "
                    f"this point. Both decodes of the original recording "
                    f"give “{new}”. The speaker uses that same letter "
                    f"again for this quantity."
                )
                result.append(
                    dict(
                        kind="named_symbol_correction",
                        card=card["knowledge_item_id"],
                        anchor=unit,
                        units=[unit, other],
                        old_text=line,
                        new_text=sentence,
                        spoken_letters=[
                            {"start_ms": s, "end_ms": e, "letter": w}
                            for w, s, e in (primary, secondary)
                        ],
                    )
                )
    return result
