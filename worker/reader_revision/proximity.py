"""Publish scope only when the recording states an estimate, the referent, and its condition."""

import re

from .numeric_revisions import norm
from .scope import BREAK

NEG = re.compile(
    r"\b(?:not|never|incorrect|false|wrong|no longer|"
    r"cannot|can't|hypothetically|suppose instead|"
    r"counterexample|mistaken)\b",
    re.I,
)
BOUND = re.compile(
    r"\b(?:if|when|while|near|within|provided|under|"
    r"as long as|only for|for sufficiently|for small|"
    r"for large)\b",
    re.I,
)
EST = re.compile(
    r"\b(?:approximates?|approximated|approximation "
    r"(?:to|of|for)|estimates?|estimate of|stand(?:s)? "
    r"in for|proxy for|can replace|may replace|negligible)\b",
    re.I,
)
STOP = set(
    (
        "a an the we it that this these those of to "
        "with or and at of our for may can as be in "
        "does is was approximately only use used when "
        "by on near within estimate estimates approximation "
        "approximates if sufficiently small large for "
        "then from actual reading value result measurement "
        "change are given you your they has will would "
        "as i know into assumption assume can equation "
        "notice hand"
    ).split()
)
DOMAIN = re.compile(
    r"\b(?:in the case of|for the class of|in the "
    r"setting of|for the range of)\s+([\w -]{3,85}?)(?=[,;.!?]|"
    r"\s+that\b)",
    re.I,
)
REL = re.compile(
    r"\b(?:the (?:difference|discrepancy|error|deviation)\s+(?:between|"
    r"in)\s+)(?P<left>[\w -]{1,70}?)\s+and\s+(?P<right>[\w "
    r"-]{1,70}?)\s+(?P<verb>is|remains|becomes|gets)\s+(?P<quality>negligible|"
    r"insignificant|small|within tolerance)\s+(?P<when>(?:for|"
    r"when|if|provided|within|near|under)\s+[^,.;!?]{3,100})",
    re.I,
)
PAIR = re.compile(
    r"\b(?P<a>(?:[a-z0-9-]+\s+){0,4}[a-z0-9-]+)\s+(?P<op>can "
    r"replace|may replace|can stand in for|serves "
    r"as (?:a )?proxy for|can approximate|can estimate)\s+(?P<b>[\w "
    r"-]{1,65}?)(?=\s*--|[.,;!?]|\s+(?:if|when|provided|"
    r"under)\b|$)",
    re.I,
)
DEFINE = re.compile(
    r"\b(?:write|denote|label|abbreviate|express|"
    r"represent|call)\s+(?P<a>[\w -]{1,58}?)\s+(?:now\s+)?(?:as|"
    r"by)\s+(?P<b>[\w -]{1,30}?)(?=[,.;!?]|$)",
    re.I,
)
LINEAR = re.compile(r"\blinear (?:combinations?|approximations?|estimates?|expressions?)\b", re.I)
DIRECT = re.compile(
    r"\b(?:approximates?|approximated|estimates|"
    r"is (?:a |an )?(?:good |useful |local )?(?:estimate|"
    r"approximation|proxy) (?:to|of|for)|(?:can|"
    r"may) (?:replace|stand in for))\b",
    re.I,
)
TENTATIVE = re.compile(
    r"\b(?:what if|we might suppose|maybe|perhaps|"
    r"hypothesi[sz]e|guess(?:es|ed)?|unconfirmed|"
    r"unverified|it is alleged|someone claimed|we "
    r"haven't checked|would (?:approximate|estimate|"
    r"replace))\b",
    re.I,
)


def plain(s):
    return " " + " ".join(norm(s)) + " "


def topic(s):
    return {q for q in norm(s) if q not in STOP}


def joined(cues):
    start = None
    last = 0
    parts = []
    for q in cues:
        if q["start_ms"] - last > 2000 or len(parts) > 27:
            parts = []
            start = None
        for text in re.findall(r".+?(?:[.!?](?=\s|$)|$)", q["text"]):
            if not text.strip():
                continue
            if start is None:
                start = q["start_ms"]
            parts.append(text.strip())
            if re.search(r"[.!?]$", text.strip()):
                yield dict(text=" ".join(parts), start_ms=start, end_ms=q["end_ms"])
                parts = []
                start = None
        last = q["end_ms"]


def exact(phrase, window, voices):
    matches = [v.exact(phrase, window["start_ms"], window["end_ms"]) for v in voices]
    if not all(matches) or max(abs(matches[0][i] - matches[1][i]) for i in (2, 3)) > 550:
        return
    a, b, s, e = matches[0]
    return dict(
        text=phrase.strip(" ,.;"),
        start_ms=s,
        end_ms=e,
        word_first=a,
        word_last=b,
        origin="asr",
        proof="complete_phrase_in_two_timed_decodes",
        alternate_start_ms=matches[1][2],
        alternate_end_ms=matches[1][3],
    )


def trim_name(s):
    s = re.split(r"\b(?:we|that|assume|then|suppose|thus|hence|therefore)\s+", s, flags=re.I)[
        -1
    ].strip()
    return re.sub(r"^(?:that|we|assume|then|so|if|when|suppose)\s+", "", s, flags=re.I)


def locate(source, cards, subjects, context):
    options = []
    for c in cards:
        old = c["text"]
        owned = c["_sources"]
        for r in owned:
            distance = max(r["start_ms"] - source["end_ms"], source["start_ms"] - r["end_ms"], 0)
            overlap = sum(plain(q) in plain(old) for q in subjects if q)
            lo = min(source["end_ms"], r["end_ms"])
            hi = max(source["start_ms"], r["start_ms"])
            boundary = any(lo <= q["start_ms"] < hi and BREAK.search(q["text"]) for q in context)
            if distance <= 17000 and overlap and not boundary:
                options.append((-overlap, distance, c["knowledge_item_id"], c))
    return min(options, key=lambda v: v[:3])[-1] if options else None


def signature(words):
    # Numbers and operators are always distinct tokens. Word-boundary differences in
    # an opaque spoken name are used for identity only, never to reconstruct notation.
    segments = []
    for term in norm(" ".join(words)):
        if term.isalpha() and term not in {
            "plus",
            "minus",
            "over",
            "not",
            "never",
            "times",
            "equal",
            "except",
            "only",
            "larger",
            "smaller",
        }:
            if segments and isinstance(segments[-1], list):
                segments[-1].append(term)
            else:
                segments.append([term])
        else:
            segments.append(term)
    return tuple(("s", "".join(x)) if isinstance(x, list) else ("v", x) for x in segments)


def between(left, right, row, voices):
    found = []
    for voice in voices:
        b = voice.exact(right, row["start_ms"], row["end_ms"])
        a = voice.exact(left, row["start_ms"], min(row["end_ms"], b[2] - 900)) if b else None
        if not a or not b or not a[1] + 1 < b[0] <= a[1] + 19:
            return
        terms = [v[0] for v in voice.ws[a[1] + 1 : b[0]]]
        found.append((signature(terms), a, b, terms))
    if (
        found[0][0] != found[1][0]
        or max(abs(found[0][pos][j] - found[1][pos][j]) for pos in (1, 2) for j in (2, 3)) > 600
    ):
        return
    return found


def raw_span(voice, a, b):
    ws = voice.ws
    return dict(
        start_ms=ws[a][1],
        end_ms=ws[b][2],
        text=" ".join(v[0] for v in ws[a : b + 1]),
        word_first=a,
        word_last=b,
        origin="asr",
        proof="ordered_recording_clause_with_opaque_spoken_name_corroborated_in_two_decodes",
    )


def alias_proof(previous, other, substitute, voices):
    for row in reversed(previous):
        if any(BREAK.search(q["text"]) for q in previous if q["start_ms"] > row["start_ms"]):
            break
        for m in DEFINE.finditer(row["text"]):
            if plain(m["a"]) != plain(other) or plain(m["b"]) != plain(substitute):
                continue
            command = m[0].split()[0]
            right = m[0][m.end("a") - m.start() :].strip()
            parts = between(command, right, row, voices)
            if parts:
                name, a, b, _ = parts[0]
                return name, raw_span(voices[0], a[0], b[1])
    return None


def select(units, cues, voices, cards):
    sentences = list(joined(cues))
    seen = set()
    output = []
    for i, row in enumerate(sentences):
        t = row["text"]
        if NEG.search(t) or BREAK.search(t) or TENTATIVE.search(t) or not EST.search(t):
            continue
        if row["end_ms"] - row["start_ms"] > 80000:
            continue
        for relation in REL.finditer(t):
            if "?" in t and (
                not re.match(
                    r"\s*[,;]\s*(?:notice|observe|recall|next|now|what|how)\b",
                    t[relation.end() :],
                    re.I,
                )
                or re.search(
                    r"\b(?:what if|is it true|can you tell|do you think|ask whether|whether)\b",
                    t[: relation.start()],
                    re.I,
                )
            ):
                continue
            prior = t[: relation.start()]
            for pair in PAIR.finditer(prior):
                sub = trim_name(pair["a"])
                target = pair["b"].strip()
                if not sub or not target or plain(sub) == plain(target):
                    continue
                left, right = relation["left"].strip(), relation["right"].strip()
                if plain(target) not in (plain(left), plain(right)):
                    continue
                other = right if plain(target) == plain(left) else left
                condition = relation["when"].strip()
                if condition.lower().endswith((" and", " or")):
                    continue
                lead = exact(sub + " " + pair["op"] + " " + target, row, voices)
                scope = exact(
                    relation["verb"] + " " + relation["quality"] + " " + condition, row, voices
                )
                if not lead or not scope or not 0 <= scope["start_ms"] - lead["end_ms"] <= 17000:
                    continue
                previous = [
                    q for q in sentences[:i] if 0 <= row["start_ms"] - q["end_ms"] <= 125000
                ]
                same = plain(sub) == plain(other)
                alias = None if same else alias_proof(previous, other, sub, voices)
                if not same and not alias:
                    continue
                intro_words = relation[0].split(left, 1)[0].strip()
                labels = between(
                    intro_words, relation["verb"] + " " + relation["quality"], row, voices
                )
                if not labels:
                    continue

                def sides(parts):
                    words = parts[3]
                    if words.count("and") != 1:
                        return
                    cut = words.index("and")
                    return (signature(words[:cut]), signature(words[cut + 1 :]))

                expected = (signature(target.split()), signature(sub.split()) if same else alias[0])
                if plain(target) == plain(right):
                    expected = tuple(reversed(expected))
                if any(sides(part) != expected for part in labels):
                    continue
                detail = raw_span(voices[0], labels[0][1][0], scope["word_last"])
                definition = alias[1] if alias else None
                domain = None
                intro = DOMAIN.search(t[pair.end() : relation.start()])
                if intro:
                    domain = exact(intro[0].strip(), row, voices)
                    if not domain:
                        continue
                terms = [sub, target]
                card = locate(lead, cards, terms, sentences)
                if not card:
                    continue
                if plain(condition) in plain(card["text"]) and EST.search(card["text"]):
                    continue
                # Retain the speaker's own relation and the stated size or operating condition.
                prefix = intro[0].strip() if intro else ""
                leadin = (
                    prefix[:1].upper() + prefix[1:] + ", the" if prefix else "The"
                ) + " speaker "
                assumed = bool(
                    re.search(
                        r"\b(?:assum(?:e|ed|ing)|suppos(?:e|ed|ing))\b", t[: relation.start()], re.I
                    )
                )
                body = (
                    leadin
                    + ("assumes that " if assumed else "states that ")
                    + sub
                    + " can serve as an approximation to "
                    + target
                    + " "
                    + condition
                    + ". The stated difference is "
                    + relation["quality"]
                    + " under that condition."
                )
                ev = dict(
                    kind="conditional_estimate",
                    card=card["knowledge_item_id"],
                    anchor=lead,
                    units=[z for z in (lead, domain, detail, definition) if z],
                    new_text=body,
                    source_roles=["substitution", "error bound and condition"],
                    picture_units=[scope],
                    require_picture=not same,
                    aliases=[sub, target, other],
                    source_formula_unresolved_by_audio=not same,
                )
                if ev["card"] not in seen:
                    output.append(ev)
                    seen.add(ev["card"])
        if (
            "?" in t
            or not DIRECT.search(t)
            or len(norm(t)) > 48
            or not BOUND.search(t)
            or REL.search(t)
        ):
            continue
        # A standalone estimate must be asserted with its complete operating condition.
        u = exact(t, row, voices)
        if not u:
            continue
        relation = DIRECT.search(t)
        before = t[: relation.start()]
        remaining = t[relation.end() :]
        limiter = BOUND.search(remaining)
        if not limiter:
            continue
        subj = list(topic(before))
        obj = list(topic(remaining[: limiter.start()]))
        if not subj or not obj:
            continue
        owner = locate(u, cards, subj + obj, sentences)
        if (
            not owner
            or owner["knowledge_item_id"] in seen
            or any(plain(t) in plain(c["text"]) for c in cards)
        ):
            continue
        if not any(plain(q) in plain(owner["text"]) for q in subj) or not any(
            plain(q) in plain(owner["text"]) for q in obj
        ):
            continue
        output.append(
            dict(
                kind="stated_estimate",
                card=owner["knowledge_item_id"],
                anchor=u,
                units=[u],
                new_text=t,
                picture_units=[],
                require_picture=False,
            )
        )
        seen.add(owner["knowledge_item_id"])
    return output
