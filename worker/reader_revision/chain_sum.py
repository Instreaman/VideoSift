"""Reconcile a stated multivariable chain rule with its own list of partial-derivative terms."""

import re
from bisect import bisect_left

LABEL = r"[a-z]"
TERM = re.compile(
    rf"(?:the )?partial (?:derivative )?of ({LABEL}) (?:with |at )?respect(?:ively)? to ({LABEL}) "
    rf"times ({LABEL}) prime of ({LABEL})",
    re.I,
)
RESULT = re.compile(rf"\b({LABEL}) prime of ({LABEL}) (?:is equal to|equals|is) ", re.I)
RESET = re.compile(
    r"\b(?:wrong|incorrect|erroneous|counterexample|"
    r"hypothetical|not (?:the |apply (?:the )?)?chain "
    r"rule|another (?:case|example|function)|new "
    r"(?:case|example|function)|change the definition|"
    r"suppose instead|nested composition)\b",
    re.I,
)


def expr(text):
    t = " ".join(re.findall(r"[a-z]+|\d+|[^\w\s,.]", text.lower()))
    head = RESULT.search(t)
    if not head:
        return None
    rest = t[head.end() :]
    terms = list(TERM.finditer(rest))
    if not 2 <= len(terms) <= 6 or rest[: terms[0].start()].strip(" ,"):
        return None
    extra = rest[terms[-1].end() :].strip(" ,")
    if extra and not re.fullmatch(r"which (?:of course )?is (?:just )?(?:one|1)(?: in)?", extra):
        return None
    ops = [
        " ".join(rest[a.end() : b.start()].strip(" ,").split())
        for a, b in zip(terms, terms[1:], strict=False)
    ]
    if any(op not in ("times", "plus") for op in ops) or "times" not in ops:
        return None
    g, tvar = head.groups()
    f = terms[0][1]
    args = [m[2] for m in terms]
    if any(m[1] != f or m[2] != m[3] or m[4] != tvar for m in terms) or len(set(args)) != len(args):
        return None
    return g, tvar, f, tuple(args), tuple(ops)


def agree(u, data, voices):
    if len(voices) != 2:
        return False
    for v in voices:
        a = bisect_left(v.t, u["start_ms"] - 160)
        b = bisect_left(v.t, u["end_ms"] + 160)
        raw = " ".join(word for word, *_ in v.ws[a:b])
        if expr(raw) != data:
            # The first word of the next sentence occasionally shares the final audio time bin.
            raw = " ".join(word for word, start, *_ in v.ws[a:b] if start < u["end_ms"])
            if expr(raw) != data:
                return False
    return True


def source_signature(u, f, args):
    pattern = rf"\b{f}\s*\(\s*" + r"\s*,\s*".join(args) + r"\s*\)"
    return bool(re.search(pattern, u["text"], re.I))


def events(units, cards, voices):
    rows = sorted(units, key=lambda u: u["start_ms"])
    result = []
    for i, u in enumerate(rows):
        data = expr(u["text"])
        if not data or not u.get("proof") or not agree(u, data, voices):
            continue
        g, t, f, args, ops = data
        before = [q for q in rows[:i] if 0 <= u["start_ms"] - q["end_ms"] < 110000]
        signatures = [q for q in before if q.get("proof") and source_signature(q, f, args)]
        if not signatures:
            continue
        signature = signatures[-1]
        nearby = [q for q in before if q["start_ms"] >= signature["start_ms"]]
        if any(RESET.search(q["text"]) for q in nearby + [u]):
            continue
        rules = [
            q
            for q in nearby
            if re.search(r"\bchain rule\b", q["text"], re.I)
            and "?" not in q["text"]
            and q.get("proof")
        ]
        if not rules:
            continue
        following = []
        for q in rows[i + 1 :]:
            if q["start_ms"] - u["end_ms"] > 85000 or RESET.search(q["text"]):
                break
            if q.get("proof") and "?" not in q["text"]:
                following.append(q)
        partial = next(
            (
                q
                for q in following
                if re.search(
                    r"\b(?:tak\w*|comput\w*|evaluat\w*) (?:the |a )?(?:partial |derivative )",
                    q["text"],
                    re.I,
                )
                and re.search(r"\bwith respect to\b", q["text"], re.I)
            ),
            None,
        )
        fixed = next(
            (
                q
                for q in following
                if re.search(
                    r"\b(?:treat\w*|hold\w*|keep\w*)\b.{1,40}\b(?:fixed|constants?)\b",
                    q["text"],
                    re.I,
                )
                and any(re.search(r"\b" + x + r"\b", q["text"], re.I) for x in args)
            ),
            None,
        )
        if not partial or not fixed:
            continue
        proof = next(
            (
                q
                for q in following
                if q["start_ms"] > fixed["end_ms"]
                and re.search(r"\bderivative with respect to\b", q["text"], re.I)
            ),
            None,
        )
        photos = list(dict((q["start_ms"], q) for q in (proof, fixed, partial) if q).values())
        basis = list(dict((q["start_ms"], q) for q in [signature, rules[-1], u, *photos]).values())
        add = " + ".join(f"(∂{f}/∂{a})({a}′({t}))" for a in args)
        for card in cards:
            lines = [v for v in card["text"].splitlines() if v == u["text"]]
            if len(lines) != 1:
                continue
            corrected = (
                f"For {f}({', '.join(args)}), the chain rule "
                f"adds the contribution from each argument: "
                f"{g}′({t}) = {add}. "
                "The recording says “times” between contributions. "
                "Multiplication applies within each contribution. "
                "Use addition between them."
            )
            result.append(
                dict(
                    kind="sum_product_dispute",
                    card=card["knowledge_item_id"],
                    anchor=u,
                    units=basis,
                    old_text=lines[0],
                    new_text=corrected,
                    spans=[
                        dict(start_ms=u["start_ms"], end_ms=u["end_ms"], role="spoken expansion")
                    ],
                    picture_units=photos,
                    require_picture=True,
                )
            )
    return result
