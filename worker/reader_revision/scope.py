"""Find local retractions and limitations using source language shared with a displayed claim."""

import re
from bisect import bisect_left

from .numeric_revisions import Audio as Voice
from .numeric_revisions import norm

PROPOSE = re.compile(
    r"\b(?:should|must|always|necessarily|exactly|"
    r"guarantees?|suggests?|might (?:expect|think)|"
    r"would (?:think|expect|give|mean|imply)|seems? "
    r"(?:to|that)|appears? to|may think|it follows|"
    r"conclude)\b",
    re.I,
)
DENY = re.compile(
    r"\b(?:don't|do not|doesn't|does not|cannot|"
    r"can't|is not|isn't|are not|aren't|was wrong|"
    r"is false|not necessarily|not always)\b",
    re.I,
)
LIMIT = re.compile(
    r"\b(?:only (?:if|when|under|for)|provided (?:that|"
    r"we)|except (?:when|if|for)|unless|as long "
    r"as|once (?:you|we|the|this)|only approximately)\b",
    re.I,
)
REPAIR = re.compile(
    r"^\s*(?:(?:now|well|wait)[, ]+)?(?:correction\b|"
    r"i (?:misspoke|meant to say|should have said)\b|"
    r"let me correct (?:that|myself)\b|more precisely\b|"
    r"to be (?:more )?precise\b|that (?:claim|statement|"
    r"rule) (?:only applies|was wrong)\b)",
    re.I,
)
BREAK = re.compile(
    r"\b(?:new (?:topic|example|experiment)|unrelated|"
    r"another (?:case|example|experiment)|different "
    r"(?:object|experiment|example|problem)|separate "
    r"(?:example|trial|problem)|second (?:example|"
    r"experiment|problem)|instead suppose|forget "
    r"that example|switch topics|switch to|change "
    r"the subject)\b",
    re.I,
)
SAME = re.compile(r"\b(?:[a-z]+|\d+)\b", re.I)
STOP = set(
    (
        "a an and at as be been both but by can could "
        "do does don dont do not for from get give "
        "has have how i if in is it its just may mean "
        "means of on one or our should so some that "
        "the their them then there these they this "
        "those to two us was we were what when which "
        "why will with would you your actually rather "
        "truly"
    ).split()
)


def words(s):
    return {t for t in SAME.findall(s.lower()) if t not in STOP}


def tokens(s):
    return [k for k in norm(s) if k not in STOP]


def overlap(a, b):
    x = words(a)
    y = words(b)
    common = x & y
    return (
        len(common) >= 2
        and len(common) / max(1, min(len(x), len(y))) >= 0.42
        and any(len(k) > 3 for k in common)
    )


def plain(s):
    return " " + " ".join(norm(s)) + " "


def near_display(t, body):
    return plain(t) in plain(body) or len(t) > 38 and plain(t)[-42:] in plain(body)


def owner_words(s, marker):
    m = marker.search(s)
    if not m:
        return set()
    pre = s[: m.start()].lower().strip()
    noun = re.search(r"\b(?:the|this|that|our|an?)\s+([a-z]+(?:\s+[a-z]+){0,2})$", pre)
    if not noun:
        return set()
    bits = noun[1].split()
    return set(bits) if not any(w in STOP for w in bits) else set()


def explicit_subject(text):
    match = re.search(
        r"\b(?:the|this|that|our|a|an)\s+([a-z]+(?: "
        r"[a-z]+){0,2}?)\s+(?:was|is|are|were|has|have|"
        r"should|must|would|does|did|will)\b",
        text,
        re.I,
    )
    if not match:
        return set()
    parts = match[1].lower().split()
    return set(parts) if not any(k in STOP for k in parts) else set()


def scope_boundary(rows, lo, hi):
    return any(lo <= q["start_ms"] < hi and BREAK.search(q["text"]) for q in rows)


def symbol_set(s):
    return set(re.findall(r"(?<![a-z])([b-hj-z])(?=_|\b)", s.lower()))


class Audio(Voice):
    def labels(self, u, axis):
        lo = bisect_left(self.t, u["start_ms"] - 320)
        hi = bisect_left(self.t, u["end_ms"] + 320)
        w = [(entry[0].lower().strip(".,?!:-"), entry[1], entry[2]) for entry in self.ws[lo:hi]]
        found = []
        for i, (t, a, _b) in enumerate(w):
            if t != axis:
                continue
            seq = []
            for v, _s, _e in reversed(w[max(0, i - 2) : i]):
                if not re.fullmatch("[a-z]{1,2}", v) or v in (
                    "a",
                    "of",
                    "is",
                    "to",
                    "in",
                    "by",
                    "on",
                    "at",
                    "we",
                    "it",
                    "as",
                ):
                    break
                seq = list(v) + seq
            if seq:
                found.append(("".join(seq), a))
        return found


def recover(cues, one, two):
    forms = [
        re.compile(
            r"\b(?:we|you|this|that|it|they|these|those)\s+(?:don't|"
            r"do not|doesn't|does not|cannot|can't|is not|"
            r"isn't|are not|aren't)\b.{3,155}?(?=,?\s+but "
            r"(?:rather|instead)|[.;!?]|$)",
            re.I,
        ),
        re.compile(
            r"\b(?:once (?:we|you|the|this)|only (?:if|when)|"
            r"provided (?:that|we)|unless|as long as)\b.{6,150}?(?=,?\s+and "
            r"(?:now|then)|[.;!?]|$)",
            re.I,
        ),
        re.compile(
            r"\b(?:just|only) (?:has|contains?|includes?)\b.{3,100}?\b(?:the "
            r")?(?:first|second|third) (?:power|order)\b",
            re.I,
        ),
    ]
    sentences = []
    buf = []
    for q in cues:
        if buf and (q["start_ms"] - buf[-1]["end_ms"] > 1900 or len(buf) >= 10):
            buf = []
        buf.append(q)
        if re.search(r"[.!?]\s*$", q["text"]):
            sentences.append((" ".join(v["text"] for v in buf), buf[0]["start_ms"], q["end_ms"]))
            buf = []
    out = []
    for text, s, e in sentences:
        if text.endswith("?") or e - s > 50000:
            continue
        parts = [m[0].strip(" ,.;:") for rx in forms for m in rx.finditer(text)]
        if DENY.search(text) or LIMIT.search(text) or REPAIR.search(text):
            parts.append(text.strip())
        for part in parts:
            if not 5 <= len(norm(part)) <= 42:
                continue
            hit = one.exact(part, s, e)
            alt = two.exact(part, s, e)
            if not hit or not alt or max(abs(hit[i] - alt[i]) for i in (2, 3)) > 550:
                continue
            if any(r["start_ms"] == hit[2] and r["end_ms"] == hit[3] for r in out):
                continue
            out.append(
                dict(
                    text=part,
                    start_ms=hit[2],
                    end_ms=hit[3],
                    word_first=hit[0],
                    word_last=hit[1],
                    origin="asr",
                    proof="same_ordered_complete_clause_in_two_timed_aac_decodes",
                    alternate_start_ms=alt[2],
                    alternate_end_ms=alt[3],
                )
            )
    return out


def events(units, cards, voices):
    one, two = voices
    us = sorted(units, key=lambda u: (u["start_ms"], u["end_ms"]))
    events = []
    texts = [(c, plain(c["text"])) for c in cards]
    for u in us:
        normalized = plain(u["text"])
        available = [
            c
            for c, text in texts
            if (normalized in text or len(u["text"]) > 38 and normalized[-42:] in text)
            and (
                "_sources" not in c
                or any(
                    q["start_ms"] <= u["start_ms"] < u["end_ms"] <= q["end_ms"]
                    and u["text"] in q["quote"]
                    for q in c["_sources"]
                )
            )
        ]
        if not available:
            continue
        owner = next(
            (c for c in available if c["knowledge_item_id"].startswith("item_")), available[0]
        )
        first_event = len(events)
        for m in re.finditer(r"\b([a-z]{2})[- ](plane|axis)\b", u["text"], re.I):
            pair, axis = m[1].lower(), m[2].lower()
            # Ordinary names such as "in plane" do not name two coordinates.
            if pair in STOP or pair[0] == pair[1] or pair in ("an", "by", "or"):
                continue
            aa = one.labels(u, axis)
            bb = two.labels(u, axis)
            if len(aa) != 1 or len(bb) != 1:
                continue
            x, t = aa[0]
            y, t2 = bb[0]
            if abs(t - t2) > 550 or not x or not y or x[0] != y[0] or x[0] in pair:
                continue
            # A partially decoded coordinate pair is insufficient to name an alternative.
            events.append(
                dict(
                    kind="spoken_label_dispute",
                    rank=90,
                    card=owner["knowledge_item_id"],
                    anchor=u,
                    units=[u],
                    label=m[0],
                    observed_audio=[x, y],
                    full_replacement=x if x == y and len(x) == 2 and x[0] != x[1] else None,
                )
            )
        following = [
            v
            for v in us
            if u["end_ms"] - 120 <= v["start_ms"] <= u["end_ms"] + 17000
            and v["end_ms"] > u["end_ms"] + 400
        ]
        for v in following:
            if v["text"].rstrip().endswith("?") or BREAK.search(v["text"]):
                continue
            explicit = REPAIR.search(v["text"])
            if not PROPOSE.search(u["text"]) and not explicit:
                continue
            if not (explicit or DENY.search(v["text"]) or LIMIT.search(v["text"])) or not overlap(
                u["text"], v["text"]
            ):
                continue
            if DENY.search(v["text"]) and re.search(
                r"^(?:if|suppos\w*|imagin\w*|what if|perhaps|maybe)\b", v["text"], re.I
            ):
                continue
            lhs = owner_words(u["text"], PROPOSE)
            rhs = owner_words(v["text"], DENY)
            if lhs and rhs and (lhs.isdisjoint(rhs) or bool(lhs - rhs and rhs - lhs)):
                continue
            a_sub = explicit_subject(u["text"])
            b_sub = explicit_subject(v["text"])
            if (
                a_sub
                and b_sub
                and (a_sub.isdisjoint(b_sub) or bool(a_sub - b_sub and b_sub - a_sub))
            ):
                continue
            if explicit and any(
                REPAIR.search(q["text"])
                and q["start_ms"] >= v["end_ms"]
                and overlap(q["text"], u["text"])
                for q in following
            ):
                continue
            if any(BREAK.search(q["text"]) for q in following if q["start_ms"] < v["start_ms"]):
                continue
            if near_display(v["text"], owner["text"]):
                continue
            # Restrict negation to the previously predicted outcome, not a different example
            # or incidental condition.
            tail = (
                re.split(DENY, v["text"], maxsplit=1)[-1] if DENY.search(v["text"]) else v["text"]
            )
            if not overlap(u["text"], tail):
                continue
            support = [
                q
                for q in us
                if v["end_ms"] - 80 <= q["start_ms"] <= v["end_ms"] + 24000
                and q["start_ms"] >= u["end_ms"]
            ]
            condition = next(
                (
                    q
                    for q in support
                    if LIMIT.search(q["text"])
                    and re.search(
                        r"\b(?:fix\w*|hold|held|constant|specif\w*|prescrib\w*|remain\w*|restrict\w*)\b",
                        q["text"],
                        re.I,
                    )
                    and not BREAK.search(q["text"])
                ),
                None,
            )
            condition = (
                condition
                if not any(
                    BREAK.search(q["text"])
                    for q in support
                    if condition and q["start_ms"] < condition["start_ms"]
                )
                else None
            )
            earlier = [
                q
                for q in us
                if 0 < u["start_ms"] - q["end_ms"] <= 115000 and not q["text"].endswith("?")
            ]
            symbols = set(re.findall(r"\b[b-hj-z]\b", v["text"].lower()))
            alternative = next(
                (
                    q
                    for q in reversed(earlier)
                    if re.search(
                        r"\b(?:don't|do not|doesn't|does not)\b.{0,55}\b(?:write|"
                        r"call|denote|label|use)\b.{0,100}\b(?:we|you|"
                        r"instead|rather)\b",
                        q["text"],
                        re.I,
                    )
                    and (
                        overlap(u["text"] + " " + v["text"], q["text"])
                        or bool(symbols & set(re.findall(r"\b[b-hj-z]\b", q["text"].lower())))
                    )
                ),
                None,
            )
            # The replacement expression and its base appear on one continuous original board.
            point = None
            if alternative and condition:
                context = [q for q in earlier if 0 < alternative["start_ms"] - q["end_ms"] < 45000]
                point = next(
                    (
                        q
                        for q in reversed(context)
                        if re.search(r"\b(?:at|take|given|choose|chosen)\b", q["text"], re.I)
                        and re.search(r"\b(?:point|reference|baseline|initial)\b", q["text"], re.I)
                        and re.search(
                            r"\b\w+_\d+|\bcoordinates?\b|\binitial values?\b", q["text"], re.I
                        )
                    ),
                    None,
                )
            scope = next(
                (
                    q
                    for q in support
                    if q.get("proof")
                    and q is not condition
                    and re.search(
                        r"\b(?:are|is|keep|keeps) (?:varying|changing)|\bnot constant\b",
                        q["text"],
                        re.I,
                    )
                ),
                None,
            )
            substitution = order = None
            if alternative and point and condition and scope:
                for q in reversed([q for q in us if 0 < u["start_ms"] - q["end_ms"] < 720000]):
                    for sub in re.finditer(
                        r"\b(?:use|using) (?:a |the )?([a-z]+(?: [a-z]+){0,3}) "
                        r"to (?:replace|approximate|estimate) ([a-z]+)",
                        q["text"],
                        re.I,
                    ):
                        name = [s.rstrip("s") for s in sub[1].lower().split()]
                        if len(name) >= 2 and all(s in alternative["text"].lower() for s in name):
                            substitution = q
                            break
                    if substitution:
                        break
                labels = symbol_set(point["text"]) & symbol_set(scope["text"])
                order = next(
                    (
                        q
                        for q in us
                        if v["end_ms"] <= q["start_ms"] < v["end_ms"] + 80000
                        and re.search(
                            r"\b(?:just|only) (?:has|contains?|includes?)\b.{0,100}\bfirst "
                            r"(?:power|order)\b",
                            q["text"],
                            re.I,
                        )
                        and len(symbol_set(q["text"]) & labels) >= 2
                        and not scope_boundary(us, v["end_ms"], q["start_ms"])
                    ),
                    None,
                )
                rate = next(
                    (
                        q
                        for q in reversed(earlier)
                        if re.search(
                            r"\b(?:derivative|partial|gradient|slope|sensitivity|rate of change)\b",
                            q["text"],
                            re.I,
                        )
                        and len(symbol_set(q["text"]) & labels) >= 2
                        and not scope_boundary(us, q["end_ms"], u["start_ms"])
                    ),
                    None,
                )
                if not rate:
                    order = None
            else:
                rate = None
            events.append(
                dict(
                    kind="spoken_qualification",
                    rank=80 + 12 * bool(condition) + 3 * bool(alternative),
                    card=owner["knowledge_item_id"],
                    anchor=u,
                    correction=v,
                    condition=condition,
                    alternative=alternative,
                    point=point,
                    variation=scope,
                    substitution=substitution,
                    order=order,
                    rate=rate if order else None,
                    units=[
                        q
                        for q in (
                            u,
                            v,
                            scope,
                            condition,
                            alternative,
                            point,
                            substitution,
                            order,
                            rate if order else None,
                        )
                        if q
                    ],
                )
            )
            break
        for event in events[first_event:]:
            event["cards"] = [c["knowledge_item_id"] for c in available]
    return sorted(events, key=lambda ev: (-ev["rank"], ev["anchor"]["start_ms"]))
