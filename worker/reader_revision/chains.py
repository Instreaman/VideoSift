"""Propose attributed instructional sequences, with explicit operations and intermediate results."""

import re
from collections import Counter


def rx(pattern):
    return re.compile(r"\b(?:" + pattern + r")\b", re.I)


PRE = rx(
    r"given|suppos(?:e|ing)|if|let|assum(?:e|ing)|"
    r"required?|provided|by definition|must|has "
    r"to|have to"
)
OP = rx(
    r"multipl(?:y|ied|ying|ication)|divid(?:e|ing|"
    r"ed)|subtract(?:ing|ed)?|add(?:ing|ed)?|substitut(?:e|"
    r"ing|ion)|apply|applied|replace|insert|remov(?:e|"
    r"ing)|eliminat(?:e|ing)|cancel(?:ing|ling)?|"
    r"reorder|rearrange|regroup|switch|combine|expand|"
    r"factor|compare|equat(?:e|ing)|differentiat(?:e|"
    r"ing)|integrat(?:e|ing)|intersect|rotate|reverse|"
    r"associate|associative|take the|set both"
)
RES = rx(
    r"equals?|equal to|must be|has to be|have to "
    r"be|must equal|has to equal|gives? (?:us|you|"
    r"the)|yields?|leaves?|is equivalent|turns out|"
    r"results? in|becomes?|conclude|implies?|reduces? "
    r"to|remains?|then|therefore"
)
END = rx(
    r"contradict(?:s|ion|ory)?|impossible|cannot "
    r"both|can.t both|inconsistent|absurd|cannot "
    r"exist|does not exist|counterexample|contrary|"
    r"incompatible|violates?|which proves|this proves|"
    r"we.ve proved"
)
ARG = rx(
    r"proof|prove|proves|corollary|deduc(?:e|ed)|"
    r"establish|necessary|sufficient|conclude|implies|"
    r"justif(?:y|ied)|follows from|demonstrate|show "
    r"that"
)
CAUSAL = rx(
    r"because|since|therefore|thus|hence|by definition|"
    r"in particular|in other words|at the same time|"
    r"as a result|conclude|implies|follows"
)
STRUCT = rx(
    r"both sides|same quantity|same result|each "
    r"side|twice|reverse|inverse|parenthes(?:is|"
    r"es)|regroup|identity|associative|reciprocal|"
    r"right side|left side|right.hand|left.hand|"
    r"multiply through"
)
RESET = rx(
    r"new example|another example|different (?:case|"
    r"object|experiment)|next (?:example|exercise|"
    r"topic)|switch topics|change the subject|leave "
    r"this example|instead suppose"
)
EMPTY = rx(
    r"^that.s it$|^which is what$|here it is|just "
    r"look at|rules of the game|this is true means "
    r"that this is true"
)
WORD = re.compile(r"[a-z]+|\d+(?:\.\d+)?", re.I)
NUM = rx(r"zero|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand")
OPS = rx(r"plus|minus|over|times|squared|cubed|sub|raised to|by a factor")


def numeric(s):
    return len(re.findall(r"\d+(?:\.\d+)?", s)) + len(NUM.findall(s))


def marks(s):
    return bool(re.search(r"(?<![A-Za-z])[A-Za-z](?![A-Za-z])|[=±×→]", s))


def valid(u):
    t = u["text"]
    return (
        bool(u.get("proof"))
        and 3 <= len(WORD.findall(t)) <= 73
        and not EMPTY.search(t)
        and not t.rstrip().endswith("?")
    )


def rankresult(t):
    return (
        2.2 * bool(RES.search(t))
        + min(4, numeric(t))
        + 0.8 * min(4, len(OPS.findall(t)))
        + min(2, len(STRUCT.findall(t)))
        + int(marks(t))
        + 0.6 * bool(CAUSAL.search(t))
        - 0.013 * max(0, len(t) - 240)
    )


def goodop(t):
    return bool(OP.search(t) and (STRUCT.search(t) or numeric(t) or RES.search(t) or marks(t)))


def near(u, v):
    return u["start_ms"] < v["end_ms"] and v["start_ms"] < u["end_ms"]


def unique(rows):
    out = []
    for r in rows:
        if r and not any(near(r, p) or r["text"] == p["text"] for p in out):
            out.append(r)
    return sorted(out, key=lambda u: u["start_ms"])


CONTEXT = rx(
    r"given|suppos(?:e|ing)|assuming|provided|if|"
    r"when|initially|at first|before|because|in "
    r"order to|to (?:determine|test|compare|establish|"
    r"check) whether"
)
ACTION = rx(
    r"first|next|then|afterward|subsequently|we "
    r"(?:can |now |then )?(?:apply|set|attach|select|"
    r"move|adjust|turn|compare|record|reverse|replace|"
    r"remove|insert|connect|disconnect|repeat|inspect|"
    r"isolate|mark|measure|count|leave|place|open|"
    r"close|route|collect)"
)
OBSERVE = rx(
    r"observe[d]?|observing|see that|saw that|find "
    r"that|found that|notice[d]?|reading|recorded|"
    r"shows? that|reported|results? (?:shows?|was|"
    r"is)|became|becomes?|remains?|stays?|rose|rises?|"
    r"fell|falls?|drops?|appears?|disappears?|stopped|"
    r"begin[s]?|started|increases?|decreases?|changes? "
    r"from|unchanged|instead of"
)
INFER = rx(
    r"therefore|thus|hence|consequently|as a result|"
    r"this (?:shows|means|confirms|establishes|demonstrates|"
    r"proves) that|so (?:we (?:know|conclude|infer|"
    r"deduce)|it follows|this (?:means|shows))|it "
    r"follows that"
)
UNSET = rx(
    r"we (?:have not|haven.t|did not|didn.t) (?:observed?|"
    r"tested|measured|recorded|verified)|(?:may|"
    r"might|could|would) (?:have |be |show|indicate|"
    r"observe|remain|appear)|we (?:expect|predict|"
    r"guess)|supposed to|a different|a separate|"
    r"the other|another|unrelated|by contrast|in "
    r"contrast|separate (?:experiment|object|device|"
    r"case)|next topic"
)
FILL = set(
    (
        "about above according after afterward again "
        "also apply assume assuming before because "
        "became becomes both called comes consequently "
        "could different does during each even every "
        "find first follows from further given have "
        "having hence here however implies initially "
        "into just know leads means measured next notice "
        "noticed observation observe observed otherwise "
        "other over place provided reading record recorded "
        "remains repeat result same second shows since "
        "some something started stays subsequently "
        "suppose test than that the their them then "
        "therefore these they thing this those thus "
        "under until using value values very want were "
        "what when where which while with would"
    ).split()
)


def entities(t):
    values = set()
    for token in re.findall(r"[a-z]{3,}", t.lower()):
        if token in FILL:
            continue
        if len(token) > 4 and token.endswith("s") and not token.endswith("ss"):
            token = token[:-1]
        values.add(token)
    return values


def in_one_card(pieces, cards):
    for card in cards:
        cursor = 0
        for u in pieces:
            found = card.find(u["text"], cursor)
            if found < 0:
                break
            cursor = found + len(u["text"])
        else:
            return True
    return False


def linked(pieces):
    subjects = [entities(u["text"]) for u in pieces]
    return all(a & b for a, b in zip(subjects, subjects[1:], strict=False))


def observational(units, cards):
    result = []
    for i in range(3, len(units)):
        rows = units[i - 3 : i + 1]
        p, o, m, z = rows
        if not all(valid(u) for u in rows) or in_one_card(rows, cards):
            continue
        if z["end_ms"] - p["start_ms"] > 53000 or any(
            not -150 <= b["start_ms"] - a["end_ms"] <= 4500
            for a, b in zip(rows, rows[1:], strict=False)
        ):
            continue
        if any(RESET.search(u["text"]) or UNSET.search(u["text"]) for u in rows):
            continue
        if not (
            CONTEXT.search(p["text"])
            and ACTION.search(o["text"])
            and OBSERVE.search(m["text"])
            and INFER.search(z["text"])
        ):
            continue
        if not linked(rows):
            continue
        result.append(
            dict(
                kind="observed_reasoning",
                score=26 + min(3, len(set.intersection(*(entities(u["text"]) for u in rows)))),
                units=rows,
                operation=o,
                intermediate=m,
                terminal=z,
            )
        )
    return result


def chains(units, cards=()):
    if isinstance(cards, str):
        cards = [cards]
    known_text = "\n".join(cards)
    us = sorted((u for u in units if valid(u)), key=lambda u: (u["start_ms"], u["end_ms"]))
    output = observational(sorted(units, key=lambda u: u["start_ms"]), cards)
    for i, z in enumerate(us):
        t = z["text"]
        contrad = bool(END.search(t))
        if not contrad and not (RES.search(t) and (CAUSAL.search(t) or ARG.search(t))):
            continue
        w = [u for u in us[max(0, i - 30) : i + 1] if z["end_ms"] - u["start_ms"] <= 81000]
        boundary = max((j for j, u in enumerate(w[:-1]) if RESET.search(u["text"])), default=0)
        w = w[boundary:]
        prior = w[:-1]
        if len(prior) < 3:
            continue
        if not contrad and not any(
            ARG.search(u["text"]) or STRUCT.search(u["text"]) for u in prior
        ):
            continue
        ops = [u for u in prior if goodop(u["text"])]
        if not ops:
            continue
        steps = []
        for operation in ops:
            after = [
                v
                for v in prior
                if operation["end_ms"] - 250 <= v["start_ms"]
                and (
                    (
                        RES.search(v["text"])
                        and (numeric(v["text"]) or marks(v["text"]) or STRUCT.search(v["text"]))
                    )
                    or (
                        OP.search(v["text"]) and (STRUCT.search(v["text"]) or RES.search(v["text"]))
                    )
                )
            ]
            if not after:
                continue
            after.sort(key=lambda v: (-rankresult(v["text"]), v["start_ms"]))
            intermediate = after[0]
            before = [
                u
                for u in prior
                if u["end_ms"] <= operation["start_ms"] + 250
                and (PRE.search(u["text"]) or RES.search(u["text"]))
            ]
            if not before:
                continue
            pre = max(
                before,
                key=lambda u: rankresult(u["text"])
                + 0.8 * bool(PRE.search(u["text"]))
                - 0.014 * (operation["start_ms"] - u["end_ms"]) / 1000,
            )
            pieces = [pre, operation, intermediate, z]
            # A second independent relation can state the other premise or the algebraic
            # grouping step.
            extras = [
                q
                for q in prior
                if q not in pieces
                and (
                    RES.search(q["text"])
                    and numeric(q["text"]) >= 2
                    or STRUCT.search(q["text"])
                    and (CAUSAL.search(q["text"]) or OP.search(q["text"]))
                )
            ]
            if extras:
                sx = max(
                    extras,
                    key=lambda v: rankresult(v["text"]) + 1.5 * bool(STRUCT.search(v["text"])),
                )
                pieces.append(sx)
            pieces = unique(pieces)
            if len(pieces) < 4 or in_one_card(pieces, cards):
                continue
            if all(p["text"] in known_text for p in pieces) and not (
                linked(pieces) and INFER.search(z["text"])
            ):
                continue
            explicit = sum(bool(STRUCT.search(p["text"])) for p in pieces)
            words = [
                {
                    v.lower()
                    for v in WORD.findall(p["text"])
                    if len(v) > 3
                    and v.lower()
                    not in {
                        "there",
                        "these",
                        "those",
                        "their",
                        "therefore",
                        "which",
                        "where",
                        "could",
                        "would",
                        "should",
                        "because",
                        "thing",
                        "means",
                        "other",
                        "again",
                        "point",
                        "think",
                        "about",
                        "being",
                        "have",
                        "that",
                        "this",
                        "what",
                        "right",
                        "with",
                        "from",
                    }
                }
                for p in pieces
            ]
            repeated = {
                k for k, n in Counter(t for group in words for t in group).items() if n >= 2
            }
            shared = sum(bool(group & repeated) for group in words)
            if shared < 3:
                continue
            score = (
                8 * contrad
                + 2 * min(explicit, 3)
                + min(5, rankresult(intermediate["text"]))
                + min(3, len(OP.findall(operation["text"])))
                + min(
                    4, len({m.group(0).lower() for p in pieces for m in CAUSAL.finditer(p["text"])})
                )
                + min(3, sum(p["text"] not in known_text for p in pieces))
                + min(3, numeric(pre["text"]))
                + 1.5 * bool(STRUCT.search(operation["text"]))
                - 0.015 * (pieces[-1]["end_ms"] - pieces[0]["start_ms"]) / 1000
            )
            steps.append(
                dict(
                    kind="contradiction" if contrad else "reasoning",
                    score=score,
                    units=pieces,
                    operation=operation,
                    intermediate=intermediate,
                    terminal=z,
                )
            )
        if steps:
            output.append(max(steps, key=lambda x: x["score"]))
    return sorted(output, key=lambda x: (-x["score"], x["units"][0]["start_ms"]))
