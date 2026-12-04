"""Validate the two operator levels of a source-defined fold over paired operands."""

import re
from bisect import bisect_left
from dataclasses import dataclass


@dataclass(frozen=True)
class Fold:
    between: str
    within: str


WORD = re.compile(r"[a-z0-9]+", re.I)
AGGREGATE = {
    "add": re.compile(
        (
            r"\b(?:add(?:ing)? (?:up |together )?|sum(?:ming)? (?:up |over )?|sum of )"
            r"(?:the |all |these |our )?(?:[a-z0-9-]+ )?(?:terms|contributions|entries|"
            r"pairs|products|summands)\b"
        ),
        re.I,
    ),
    "multiply": re.compile(
        (
            r"\b(?:multiply(?:ing)? (?:together )?|product of )(?:the |all |these |our )"
            r"?(?:[a-z0-9-]+ )?(?:terms|entries|pairs|groups)\b"
        ),
        re.I,
    ),
}
PART = re.compile(
    (
        r"\b(?:each|every|one|an individual) (?:term|entry|contribution|summand|pair)"
        r"\s+(?:consists? of|contains?|has|is(?: made (?:up )?of)?|combines?)\s+(?:the |a "
        r")?(?:(two|2|both) (factors|addends|summands)|(?P<op>product|sum) of (?:the |our "
        r")?(?:two|2|both)\b)"
    ),
    re.I,
)
OUTER = re.compile(r"\b(?P<op>sum|product)\b(?:\s+of)?\s*[,;:]?\s+(?P<expr>.+)", re.I)
INNER = re.compile(r"\b(plus|times|multiplied by|added to)\b", re.I)
SCOPE = re.compile(
    (
        r"\b(?:as (?:the |our )?(?:index|subscript)|(?:for|over) (?:each|all|every)|"
        r"(?:range[sd]?|running|runs) (?:from|through|over))\b"
    ),
    re.I,
)
LINK = re.compile(
    (
        r"\b(?:rewritten|rewriting|rewrite|writing|written|write|express(?:ed|ing)?)\b.{0,"
        r"80}\b(?:compact\w*|short\w*|equivalent\w*|same (?:sum|product|expression))\b|"
        r"\b(?:compact|equivalent|shorter) (?:form|notation|expression|version)\b"
    ),
    re.I,
)
RESET = re.compile(
    (
        r"\b(?:(?:different|another|separate|new)\s+(?:case|problem|device|object|"
        r"function|sum|product|rule|model|example|trial|experiment|convention|quantity)|"
        r"(?:switch|turn|move on) to|(?:new|changed?) (?:assumption|definition)|on the "
        r"other hand|formerly|used to|previous example|counterexample|incorrect|rejected|"
        r"wrong|hypothetical|suppose instead|for comparison)\b"
    ),
    re.I,
)
NO = re.compile(
    r"\b(?:not|never|maybe|might|would|should we|what if|unless|instead of|possibly|perhaps)\b",
    re.I,
)
LEAVE = re.compile(
    (
        r"\b(?:set|put|lay|leave)\b[^.!?]{1,70}\b(?:aside|away|behind)\b|\b(?:close|"
        r"discard|finish with) (?:the|this|our)\b"
    ),
    re.I,
)
JOIN_NAME = {"plus": "add", "added to": "add", "times": "multiply", "multiplied by": "multiply"}


def words(s):
    return WORD.findall(s.lower().replace("’", "'"))


def window(row, voice, pad=0):
    lo = bisect_left(voice.t, row["start_ms"] - pad)
    hi = bisect_left(voice.t, row["end_ms"] + pad)
    return voice.ws[lo:hi]


def as_text(rows):
    return " ".join(q[0] for q in rows)


def aggregate(t):
    kinds = [k for k, r in AGGREGATE.items() if r.search(t)]
    return kinds[0] if len(kinds) == 1 and not NO.search(t) and not RESET.search(t) else None


def content(t):
    part = PART.search(t)
    if not part or NO.search(t) or RESET.search(t):
        return
    op = "multiply" if (part[2] or part["op"]).lower() in ("factors", "product") else "add"
    return op, part


def uttered(t):
    if RESET.search(t):
        return
    t = t.lower().replace("_", " sub ").replace("’", "'")
    for m in OUTER.finditer(t):
        lead = t[: m.start()].strip(" ,:;.")
        # A claim in a quotation, a rejected draft, or an instruction not to
        # write the expression is not an endorsement. Admit a small set of
        # affirmative frames, including the conventional first-person proposal.
        proposal = r"why don't we (?:just )?(?:write|express|say)\b"
        declarative = (
            r"(?:(?:so|now|therefore|hence|thus)[ ,]+)?(?:this|that|it|our (?:expression|"
            r"formula|result)) (?:is|equals)(?: the)?$"
        )
        assertion = (
            r"^(?:we|i) (?:can |shall |will |now |simply |therefore )*(?:write|express|"
            r"obtain|have)(?: this| it)?(?: as)?(?: the)?$"
        )
        if re.match(proposal, lead):
            if NO.search(re.sub(proposal, "", lead)) or re.search(
                r"\b(?:student|proposed|reject\w*|incorrect\w*|wrong)\b", lead
            ):
                continue
        elif (
            lead not in ("", "the")
            and not re.fullmatch(declarative, lead)
            and not re.fullmatch(assertion, lead)
        ):
            continue
        expr = m["expr"]
        scope = SCOPE.search(expr)
        if not scope:
            continue
        body = expr[: scope.start()].strip(" ,;.")
        ops = list(INNER.finditer(body))
        if len(ops) != 1:
            continue
        op = ops[0]
        a, b = body[: op.start()], body[op.end() :]
        # Retain distinct, explicit operands on both sides. An inner plural
        # sum or nested arithmetic must not be flattened into this two-operand model.
        if re.search(
            r"\b(?:sum|product|minus|divided|negative|or|instead|except|not)\b|[+*/()=]", body
        ):
            continue
        if not 2 <= len(words(a)) <= 16 or not 2 <= len(words(b)) <= 18:
            continue
        if words(a) == words(b) or NO.search(t[m.start() :]):
            continue
        return (
            Fold("add" if m["op"] == "sum" else "multiply", JOIN_NAME[op[1]]),
            op[1],
            words(a),
            words(b),
        )


def term_source(u, voices):
    parsed = content(u["text"])
    if not parsed:
        return
    op, part = parsed
    anchor = (part[1] + " " + part[2]).lower() if part[1] else part["op"].lower() + " of"
    support = []
    full_matches = []
    for v in voices:
        ws = window(u, v, 2300)
        if not (p := v.exact(anchor, u["start_ms"] - 2200, u["end_ms"])):
            return
        support.append((p[2], p[3]))
        if (q := content(as_text(ws))) and q[0] == op:
            # Recover the entire definition from its actual word clock if the
            # original cue starts after the phrase; the other decode must still
            # contain the decisive 'two factors/addends' inside the source window.
            t = q[1][0]
            if hit := v.exact(t, u["start_ms"] - 2300, u["end_ms"]):
                full_matches.append(hit)
    if not full_matches or max(x[0] for x in support) - min(x[0] for x in support) > 550:
        return
    offset = min(q[2] for q in full_matches)
    if offset < u["start_ms"] - 150:
        return dict(
            u,
            start_ms=offset,
            original_verified_extent=[u["start_ms"], u["end_ms"]],
            proof="full_definition_in_original_audio_plus_decisive_operand_count_in_both_decodes",
        )
    return u


def spoken_expression(u, voices):
    original = uttered(u["text"])
    if not original:
        return
    fold, name, left, right = original
    matches = []
    for v in voices:
        ws = window(u, v, 200)
        t = as_text(ws)
        data = uttered(t)
        if not data or data[0] != fold or data[1] != name:
            return
        # Two independent decodes must identify the operand families on both
        # sides. The rule never fills an unreadable subscript in a formula.
        for source, heard in zip((left, right), data[2:], strict=False):
            if not (
                (set(source) - {"the", "of", "with", "respect", "to", "sub", "a", "an"})
                & set(heard)
            ):
                return
        p = v.exact(name, u["start_ms"], u["end_ms"])
        if not p:
            return
        matches.append((p[2], p[3]))
    if max(q[0] for q in matches) - min(q[0] for q in matches) > 550:
        return
    return fold, name, min(q[0] for q in matches), max(q[1] for q in matches)


def events(units, cards, voices):
    if len(voices) != 2:
        return []
    rows = sorted(units, key=lambda u: u["start_ms"])
    found = []
    for i, u in enumerate(rows):
        if not u.get("proof") or not (spoken := spoken_expression(u, voices)):
            continue
        fold, word, lo, hi = spoken
        earlier = [
            q for q in rows[:i] if q.get("proof") and 0 <= u["start_ms"] - q["end_ms"] <= 50000
        ]
        following = [
            q for q in rows[i + 1 :] if q.get("proof") and 0 <= q["start_ms"] - u["end_ms"] <= 14000
        ]
        if not (
            f := next(
                (q for q in following if LINK.search(q["text"]) and not NO.search(q["text"])), None
            )
        ):
            continue
        if not any(LINK.search(as_text(window(f, v, 300))) for v in voices):
            continue
        last = [(q, content(q["text"])) for q in earlier if content(q["text"])]
        if len(last) != 1:
            continue
        definition, parsed = last[0]
        outer = [
            q
            for q in earlier
            if q["end_ms"] <= definition["start_ms"] + 300 and aggregate(q["text"])
        ]
        if len(outer) != 1:
            continue
        a = outer[0]
        between = rows[rows.index(a) : rows.index(f) + 1]
        if any(RESET.search(q["text"]) or LEAVE.search(q["text"]) for q in between):
            continue
        if any(
            q not in (a, definition, u)
            and (aggregate(q["text"]) or content(q["text"]) or uttered(q["text"]))
            for q in between
        ):
            continue
        if not all(aggregate(as_text(window(a, v, 280))) == fold.between for v in voices):
            continue
        if aggregate(a["text"]) != fold.between or parsed[0] == fold.within:
            continue
        # Link both operand descriptions to the preceding explanation. The
        # lexical anchors must be exclusive to their side and heard on the film.
        expression = uttered(u["text"])
        skip = set(
            (
                "the a an partial derivative of with respect to sub each first second "
                "times plus per factor term fraction our for one two as index subscript"
            ).split()
        )
        left = set(expression[2]) - set(expression[3]) - skip
        right = set(expression[3]) - set(expression[2]) - skip

        def cited(side, earlier=earlier, definition=definition):
            for q in reversed([q for q in earlier if q["start_ms"] >= definition["end_ms"]]):
                names = {
                    w for w in words(q["text"].replace("_", " ")) if w in side and not w.isdigit()
                }
                if not names:
                    continue
                if any(
                    all(
                        any(
                            w == n or re.fullmatch(re.escape(n) + r"\d+", w)
                            for w in words(as_text(window(q, v, 300)))
                        )
                        for v in voices
                    )
                    for n in names
                ):
                    return q

        first_anchor, second_anchor = cited(left), cited(right)
        if not first_anchor or not second_anchor:
            continue
        confirmed = term_source(definition, voices)
        if not confirmed:
            continue
        targets = [
            c
            for c in cards
            if c["text"].splitlines().count(u["text"]) == 1
            and any(
                s["start_ms"] <= u["start_ms"] < u["end_ms"] <= s["end_ms"] for s in c["_sources"]
            )
        ]
        if len(targets) != 1:
            continue
        first = "Add the terms" if fold.between == "add" else "Multiply the terms"
        second = "multiply the two factors" if parsed[0] == "multiply" else "add the two addends"
        a_text = " ".join(expression[2])
        b_text = " ".join(expression[3])
        op_mark = "×" if parsed[0] == "multiply" else "+"
        text = (
            f"{first}. Within each term, {second}: ({a_text}) {op_mark} ({b_text}). The "
            f"spoken “{word}” between them conflicts with the stated term structure."
        )
        question = (
            "Which operation combines the terms, and which operation combines the two "
            "operands within each term?"
        )
        evidence = list(
            {q["start_ms"]: q for q in [a, confirmed, first_anchor, second_anchor, u, f]}.values()
        )
        found.append(
            dict(
                kind="operator_scope_conflict",
                card=targets[0]["knowledge_item_id"],
                old_text=u["text"],
                new_text=text,
                anchor=u,
                new_question=question,
                units=evidence,
                picture_units=[confirmed],
                require_picture=True,
                spans=[dict(start_ms=lo, end_ms=hi, role="spoken operator")],
            )
        )
    return found
