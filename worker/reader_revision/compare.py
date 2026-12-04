"""Find a source-stated cell in a comparison explicitly introduced by the lecturer."""

import re
from bisect import bisect_left

from .numeric_revisions import norm

RESET = re.compile(
    r"\b(?:another (?:sample|example|experiment|"
    r"trial)|unrelated|(?:new|different|separate) "
    r"(?:experiment|example|object|sample|problem)|"
    r"switch topics|different occasion)\b",
    re.I,
)
CONTEXT = re.compile(
    r"\b(?:using|use|with|for|under|according to|in terms of|in|by)\s+(?:the |an? )?$", re.I
)
CONTENT = re.compile(r"\b[a-z][a-z-]*\b", re.I)
STOP = set(
    (
        "a all an and any are as at be because being "
        "both by case cases either for from how if "
        "in is it its just let like may my no not of "
        "on or other our same some than that the them "
        "then there these they this those to use using "
        "we what when where which whichever will with "
        "would you your"
    ).split()
)
GENERIC = {
    "expression",
    "reading",
    "quantity",
    "result",
    "formula",
    "value",
    "one",
    "answer",
    "same",
    "combination",
    "relationship",
    "case",
    "system",
    "example",
}
UNCERTAIN = re.compile(
    r"\b(?:might|perhaps|hypothetically|would expect|"
    r"fill in|worksheet|template|guess|placeholder|"
    r"illustrative only|predict(?:ed|ion)?|what "
    r"would|what is the|left blank|do not know|do "
    r"not have|not available|not measured|instead "
    r"assume|will (?:read|register|measure)|would "
    r"(?:read|register|measure)|suppos(?:e|ing))\b",
    re.I,
)
CONDITIONAL = re.compile(
    r"\bif\b[^.!?]{0,65}\b(?:were|would|hypothetical)\b|\b(?:blank|unknown|pending|unspecified)\b",
    re.I,
)
CONTEXT_ID = re.compile(
    r"\b(?:on|in|from|for|using|with)\s+(?:the\s+)?(sample|specimen|subject|batch|lot|unit|trial|device)\s+([\w-]+)",
    re.I,
)
SYMBOLIC = re.compile(r"[/^_=×÷√]|\b(?:plus|minus|divided by|times|squared|cubed)\b", re.I)
SAME = re.compile(
    r"\b(?:the )?same ([a-z]+(?: [a-z]+){0,2}?)(?: "
    r"in each| in both| for (?:both|each)|,? whichever|"
    r",? regardless| no matter|[.,;!?]|$)",
    re.I,
)


def stem(s):
    return s[:-1] if len(s) > 4 and s.endswith("s") and not s.endswith("ss") else s


def word(t):
    return [stem(x) for x in CONTENT.findall(t.lower()) if x not in STOP]


def flat(t):
    return " " + " ".join(norm(t)) + " "


def property_name(t):
    s = re.sub(
        r"^(?:(?:its|the|an?|this|our|that|measured|recorded|corresponding|resulting) )+",
        "",
        t.strip(),
        flags=re.I,
    )
    return " ".join(s.split())


def sentences(cues):
    rows = []
    parts = []
    start = None
    end = 0
    for q in cues:
        if parts and (q["start_ms"] - end > 2100 or len(parts) > 17):
            parts = []
            start = None
        end = q["end_ms"]
        for chunk in re.findall(r".+?(?:[.!?](?=\s|$)|$)", q["text"]):
            if not chunk.strip():
                continue
            if start is None:
                start = q["start_ms"]
            parts.append(chunk.strip())
            if re.search(r"[.!?]$", chunk.strip()):
                rows.append(dict(text=" ".join(parts), start_ms=start, end_ms=end))
                parts = []
                start = None
    return rows


def series(text):
    patterns = [
        r"\beither\s+([^.;:!?]+)",
        r"\b(?:compare|contrast|comparing|contrasting)\s+(?:the "
        r"(?:following|two|three|four) [^,:]{2,25}[:,]\s*)?([^.;!?]+)",
        r"\b(?:methods|alternatives|cases|approaches|conditions|representations)\s*(?:are|:)\s*([^.;!?]+)",
    ]
    for expr in patterns:
        for m in re.finditer(expr, text, re.I):
            tail = m[1].strip(" ,")
            chunks = re.split(r"(?:\s+or\s+|,\s*(?:and |or )?)", tail, flags=re.I)
            if len(chunks) < 2:
                chunks = re.split(r"\s+and\s+", tail, flags=re.I)
            if not 2 <= len(chunks) <= 4:
                continue
            labels = []
            for _i, s in enumerate(chunks):
                s = re.sub(r"^(?:the|an?)\s+", "", s.strip(), flags=re.I)
                terms = s.split()
                if not 1 <= len(terms) <= 4 or any(
                    t.lower() in ("we", "is", "are", "on", "to", "of", "which", "when", "that")
                    for t in terms
                ):
                    break
                name = " ".join(terms).strip(" ,")
                if (
                    not re.fullmatch(r"[\w'-]+(?: [\w'-]+)*", name)
                    or not set(name.lower().split()) - STOP
                ):
                    break
                labels.append(name)
            if len(labels) == len(chunks) and len(set(v.lower() for v in labels)) == len(labels):
                yield labels


def parse(sentence, names):
    t = sentence["text"]
    matches = []
    for n, name in enumerate(names):
        for m in re.finditer(r"\b" + re.escape(name) + r"\b", t, re.I):
            if not CONTEXT.search(t[max(0, m.start() - 48) : m.start()]) and m.start() > 6:
                continue
            rest = t[m.end() :].strip()
            # A group noun after a case label can introduce the property after a comma.
            match = re.match(
                r"(?:[\w' -]{1,30},\s*|,\s*|\s*)(?:the |its "
                r"|our |a |an |this )?([a-z][a-z -]{0,38}?)\s+(is|"
                r"was|are|were|equals?|reads?|measures?|measured|"
                r"registered|registers?|becomes?|gives?)\s+(.+)",
                rest,
                re.I,
            )
            if not match:
                continue
            prop = property_name(match[1])
            tokens = word(prop)
            if not tokens or not 1 <= len(prop.split()) <= 4:
                continue
            # Preserve spoken group nouns and remove only leading whitespace/punctuation.
            end = m.end() + len(t[m.end() :]) - len(rest) + match.start(2)
            head = t[m.start() : end].strip(" ,")
            matches.append(
                dict(
                    case=n,
                    case_name=name,
                    prop=prop,
                    head=head,
                    value=match[3].strip(),
                    sentence=sentence,
                )
            )
    return matches


def same_property(a, b):
    return bool(word(a)) and word(a) == word(b)


def asserted(q):
    t = q["text"]
    return not (t.rstrip().endswith("?") or UNCERTAIN.search(t) or CONDITIONAL.search(t))


def identity_agrees(one, other):
    def labels(text):
        return {
            (kind.lower(), value.lower())
            for kind, value in CONTEXT_ID.findall(text)
            if value.lower() not in STOP | {"read", "shows", "measures", "gives"}
        }

    a, b = labels(one), labels(other)
    return not (a or b) or a == b


def ownership(unit, citations):
    return [
        c["evidence_id"]
        for c in citations
        if c["start_ms"] <= unit["start_ms"] < unit["end_ms"] <= c["end_ms"]
        and unit["text"] in c["quote"]
    ]


def observed_value(row, head):
    if not asserted(row):
        return False
    tokens = flat(row["text"])
    start = flat(head)
    if start not in tokens:
        return False
    tail = tokens.split(start, 1)[1].strip().split()
    return len(tail) >= 2 and tail[0] in {
        "is",
        "was",
        "were",
        "are",
        "equal",
        "read",
        "reads",
        "measure",
        "measures",
        "measured",
        "registered",
        "registers",
        "becomes",
        "gives",
    }


def support(cell, units, voices):
    sent = cell["sentence"]
    text = sent["text"]
    cell["prop"]
    if not asserted(sent):
        return
    lo, hi = sent["start_ms"], sent["end_ms"]
    nominal = [v.exact(cell["head"], lo, hi) for v in voices]
    if not all(nominal) or max(abs(nominal[0][i] - nominal[1][i]) for i in (2, 3)) > 600:
        return
    target = next(
        (
            u
            for u in units
            if u["start_ms"] < hi + 600
            and u["end_ms"] > lo - 600
            and flat(text) in flat(u["text"])
            and asserted(u)
        ),
        None,
    )
    fragment = (
        cell["head"]
        + " "
        + text[text.lower().index(cell["head"].lower()) + len(cell["head"]) :].strip(" ,")
    )
    if not target:
        full = [v.exact(text, lo, hi) for v in voices]
        if all(full) and max(abs(full[0][i] - full[1][i]) for i in (2, 3)) <= 650:
            a, b, s, e = full[0]
            target = dict(
                start_ms=s,
                end_ms=e,
                text=text,
                word_first=a,
                word_last=b,
                origin="asr",
                proof="same_complete_case_property_value_in_two_aac_windows",
            )
    if target:
        # Quantities must keep their actual signs, units and modifiers all the way to the
        # spoken value.
        if not all(v.exact(text, lo, hi) for v in voices):
            target = None
    if target:
        return dict(unit=target, mode="spoken_value")
    if not SYMBOLIC.search(cell["value"]):
        return
    # Layout-ambiguous audio is not translated into an equation. Verify a bounded spoken
    # utterance and leave every mathematical symbol on the original video frame.
    after = [
        u
        for u in units
        if nominal[0][3] + 400 < u["start_ms"] <= hi + 1200
        and abs(u["start_ms"] - hi) <= 1700
        and u.get("proof")
    ]
    if not after:
        return
    stop = min(after, key=lambda u: abs(u["start_ms"] - hi))["start_ms"]
    tracks = []
    for voice, match in zip(voices, nominal, strict=False):
        a = match[0]
        b = bisect_left(voice.t, stop - 70) - 1
        if b <= match[1] or b - a > 55 or abs(voice.ws[b][2] - stop) > 400:
            return
        tracks.append((a, b, " ".join(v[0] for v in voice.ws[a : b + 1])))

    def signature(s):
        # Word-boundary variation in compact letter strings is permitted solely for
        # timing this image. Keep numbers, signs, negation and spoken operators distinct.
        terms = norm(s)
        blocks = []
        for term in terms:
            if re.fullmatch(r"[a-z]{1,6}", term) and term not in {
                "plus",
                "minus",
                "not",
                "never",
                "times",
                "over",
                "zero",
                "equal",
                "except",
                "only",
                "less",
                "more",
            }:
                if blocks and isinstance(blocks[-1], list):
                    blocks[-1].append(term)
                else:
                    blocks.append([term])
            else:
                blocks.append(term)
        return [("letters", "".join(v)) if isinstance(v, list) else ("token", v) for v in blocks]

    if signature(tracks[0][2]) != signature(tracks[1][2]):
        return

    def markers(seq):
        return [
            term
            for term in norm(seq)
            if re.fullmatch(r"\d+(?:\.\d+)?", term)
            or term
            in {"plus", "minus", "not", "never", "squared", "cubed", "except", "less", "more"}
        ]

    if markers(fragment) != markers(tracks[0][2]):
        return

    # The author's expression can nominate a frame when the same letters/digits/operators
    # were spoken in order. Slash layout remains a visual claim: compact speech cannot
    # establish whether adjacent letters form a quotient, an index, or a single name.
    def spelling(value):
        terms = norm(value.replace("/", " "))
        return "".join(terms)

    spoken = voices[0].ws[nominal[0][1] + 1 : tracks[0][1] + 1]
    if not spoken or norm(spoken[0][0]) not in (["is"], ["are"], ["was"], ["were"], ["equal"]):
        return
    if spelling(cell["value"]) != spelling(" ".join(v[0] for v in spoken[1:])):
        return
    a, b, t = tracks[0]
    return dict(
        mode="original_board",
        unit=dict(
            start_ms=voices[0].ws[a][1],
            end_ms=voices[0].ws[b][2],
            text=t,
            word_first=a,
            word_last=b,
            origin="asr",
            proof=(
                "two_aac_case_property_labels_and_uninterpreted_phonetics; "
                "math layout only on original frame"
            ),
        ),
    )


def candidates(units, cues, voices, notes):
    sentences_ = sentences(cues)
    display = [z["text"] for z in notes["summary"]["items"]]
    card_owners = {
        z["knowledge_item_id"]: set(z["evidence_ids"]) for z in notes["summary"]["items"]
    }
    out = []
    seen = set()
    for enumeration in units:
        for names in series(enumeration["text"]):
            if not ownership(enumeration, notes["citations"]):
                continue
            win = [q for q in sentences_ if abs(q["start_ms"] - enumeration["start_ms"]) <= 180000]
            rows = [cell for s in win for cell in parse(s, names)]
            if len(set(r["case"] for r in rows)) < 2:
                continue
            for cell in rows:
                sent = cell["sentence"]
                prop = cell["prop"]
                subj = word(prop)
                if not subj or set(subj) <= GENERIC or not asserted(sent):
                    continue
                if (sent["start_ms"], cell["head"]) in seen:
                    continue
                peers = [
                    q
                    for q in units
                    if abs(q["start_ms"] - sent["start_ms"]) <= 90000
                    and ownership(q, notes["citations"])
                ]
                vertical = []
                for r in rows:
                    if (
                        r["case"] != cell["case"]
                        or same_property(r["prop"], prop)
                        or set(word(r["prop"])) <= GENERIC
                        or not asserted(r["sentence"])
                    ):
                        continue
                    if not identity_agrees(sent["text"], r["sentence"]["text"]):
                        continue
                    for q in peers:
                        if (
                            q["start_ms"] < r["sentence"]["end_ms"]
                            and r["sentence"]["start_ms"] < q["end_ms"]
                            and observed_value(q, r["head"])
                        ):
                            vertical.append(q)
                            break
                if not vertical:
                    continue
                stated = [(q, m[1]) for q in peers if (m := SAME.search(q["text"]))]
                exact_shared = [q for q, p in stated if same_property(p, prop)]
                shared = list(exact_shared)
                for q, short in stated:
                    terms = word(short)
                    if (
                        terms
                        and len(terms) < len(subj)
                        and subj[: len(terms)] == terms
                        and any(abs(q["start_ms"] - v["start_ms"]) <= 25000 for v in exact_shared)
                    ):
                        shared.append(q)
                witnesses = []
                for other in rows:
                    if (
                        other["case"] == cell["case"]
                        or not asserted(other["sentence"])
                        or not identity_agrees(sent["text"], other["sentence"]["text"])
                    ):
                        continue
                    if abs(other["sentence"]["start_ms"] - sent["start_ms"]) > 85000:
                        continue
                    peer = next(
                        (
                            u
                            for u in peers
                            if u["start_ms"] < other["sentence"]["end_ms"]
                            and other["sentence"]["start_ms"] < u["end_ms"]
                            and observed_value(u, other["head"])
                        ),
                        None,
                    )
                    if not peer:
                        continue
                    if same_property(other["prop"], prop):
                        witnesses.append(peer)
                    elif set(word(other["prop"])) <= GENERIC and any(
                        abs(u["start_ms"] - peer["end_ms"]) < 14000 for u in shared
                    ):
                        witnesses.append(peer)
                if not witnesses:
                    continue
                if any(
                    any(
                        r["case"] == cell["case"]
                        and same_property(r["prop"], prop)
                        and asserted(r["sentence"])
                        and re.search(r"[^\W_]", r["value"])
                        for r in parse(dict(text=line), names)
                    )
                    for t in display
                    for line in t.splitlines()
                ):
                    continue
                near = min(witnesses, key=lambda q: abs(q["start_ms"] - sent["start_ms"]))
                lo = min(sent["start_ms"], near["start_ms"], enumeration["start_ms"])
                hi = max(sent["end_ms"], near["end_ms"], enumeration["end_ms"])
                if any(RESET.search(q["text"]) for q in win if lo <= q["start_ms"] < hi):
                    continue
                certified = support(cell, units, voices)
                if not certified:
                    continue
                ids = set(ownership(near, notes["citations"]))
                owner = next((cid for cid, m in card_owners.items() if ids & m), None)
                if not owner:
                    continue
                event = dict(
                    kind="parallel_comparison",
                    card=owner,
                    case=cell["case_name"],
                    property=prop,
                    head=cell["head"],
                    mode=certified["mode"],
                    fact=certified["unit"],
                    enumeration=enumeration,
                    peer=near,
                    vertical=min(vertical, key=lambda q: abs(q["start_ms"] - sent["start_ms"])),
                    related=sorted(shared, key=lambda q: abs(q["start_ms"] - near["end_ms"]))[:1],
                    source_value=cell["value"] if certified["mode"] == "spoken_value" else None,
                    rank=5 + len(names),
                )
                out.append(event)
                seen.add((sent["start_ms"], cell["head"]))
    return sorted(out, key=lambda e: (-e["rank"], e["fact"]["start_ms"]))
