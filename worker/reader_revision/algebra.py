"""Closed algebraic checks on explicitly spoken equalities, source conditions and operations."""

import re
from fractions import Fraction

from .chains import END, RESET, unique
from .numeric_revisions import NUMBER

DENIED = re.compile(
    r"\b(?:false (?:that|to)|untrue|incorrect(?:ly)?|"
    r"mistak(?:e|en)|wrong(?:ly)?|counterfactual|"
    r"not (?:true|given|assuming|allowed|necessarily)|"
    r"(?:do not|don't|never) (?:assume|multiply|"
    r"cancel)|does not (?:hold|exist|apply)|cannot "
    r"(?:assume|use|cancel)|without (?:an? )?inverse)\b",
    re.I,
)


def number(s):
    return re.sub(
        r"\b(?:" + ("|".join(NUMBER)) + r")\b", lambda m: NUMBER[m[0].lower()], s, flags=re.I
    )


def linear_clause(t):
    t = number(t).strip(" .?!")
    t = re.sub(r"\b(?:equals|equal to|has to equal|must equal|is equal to)\b", "=", t, flags=re.I)
    m = re.search(r"(.+?)\s*=\s*(-?\d{1,4})$", t)
    if not m:
        return
    left = re.sub(
        r"^(?:this (?:says|means) that|that|we (?:have|obtain)|to the fact that)\s+",
        "",
        m[1],
        flags=re.I,
    ).strip()
    left = re.sub(r"([a-z])\s*_\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)", r"\1[\2,\3]", left, flags=re.I)
    left = re.sub(r"([a-z])\s+sub\s+(\d+)\s*,\s*(\d+)", r"\1[\2,\3]", left, flags=re.I)
    left = re.sub(r"([a-z])\s+sub\s+(\d+)\b", r"\1[\2]", left, flags=re.I)
    left = re.sub(r"\(\s*([a-z](?:\[\d+(?:,\d+)?\])?)\s*\)", r" \1 ", left, flags=re.I)
    if "(" in left or ")" in left:
        return
    left = left.replace(" times ", " ").replace(" plus ", "+").replace(" minus ", "-").strip()
    terms = re.findall(r"[+-]?[^+-]+", left)
    if not terms or "".join(terms) != left or len(terms) > 6:
        return
    answer = {}
    for term in terms:
        z = re.fullmatch(r"\s*([+-]?)\s*(\d{1,3})?\s*([a-z](?:\[\d+(?:,\d+)?\])?)\s*", term, re.I)
        if not z:
            return
        k = z[3]
        answer[k] = answer.get(k, 0) + (-1 if z[1] == "-" else 1) * int(z[2] or 1)
    if any(v == 0 for v in answer.values()):
        return
    return answer, int(m[2])


def show(d):
    label = ""
    for x, c in d.items():
        label += (
            ((" − " if c < 0 else " + ") if label else ("−" if c < 0 else ""))
            + (str(abs(c)) if abs(c) != 1 else "")
            + x
        )
    return label


def symbolic(us):
    us = sorted(us, key=lambda u: u["start_ms"])
    out = []
    equations = []
    for i, u in enumerate(us):
        parsed = linear_clause(u["text"])
        if parsed:
            a, y = parsed
            for j, v, b, x in equations[-7:]:
                if u["start_ms"] - v["end_ms"] > 65000 or set(a) != set(b) or len(a) < 2:
                    continue
                if any(RESET.search(z["text"]) for z in us[j + 1 : i]):
                    continue
                ratios = {Fraction(a[k], b[k]) for k in a}
                if len(ratios) != 1:
                    continue
                k = ratios.pop()
                if k.denominator != 1 or abs(k) > 25 or k == 1 or k * x == y:
                    continue
                nearby = [z for z in us[i + 1 : i + 28] if z["start_ms"] - u["end_ms"] <= 66000]
                endings = [
                    z for z in nearby if END.search(z["text"]) and not z["text"].endswith("?")
                ]
                terminal = min(
                    endings,
                    key=lambda z: (
                        not bool(re.search(r"\b(?:cannot|does not) exist\b", z["text"], re.I)),
                        z["start_ms"],
                    ),
                    default=None,
                )
                if not terminal or any(
                    RESET.search(q["text"]) for q in nearby if q["start_ms"] <= terminal["start_ms"]
                ):
                    continue
                clean = [v, u]
                scaled = next(
                    (
                        z
                        for z in nearby
                        if linear_clause(z["text"]) == (a, k * x)
                        and z["end_ms"] <= terminal["end_ms"]
                    ),
                    None,
                )
                if scaled:
                    clean.append(scaled)
                command = next(
                    (
                        z
                        for z in nearby
                        if re.search(r"\b(?:multipl\w+|scal\w+) both sides\b", z["text"], re.I)
                        and z["end_ms"] <= terminal["end_ms"]
                    ),
                    None,
                )
                if command:
                    clean.append(command)
                clean.append(terminal)
                label = ""
                if all("[" in name for name in b):
                    labels = {name: chr(ord("P") + j) for j, name in enumerate(b)}
                    label = (
                        "Let "
                        + ", ".join(labels.values())
                        + " stand for the distinct entries in the order spoken. "
                    )
                else:
                    labels = {name: name for name in b}
                pa = {labels[key]: v for key, v in a.items()}
                pb = {labels[key]: v for key, v in b.items()}
                body = label + (
                    f"The stated conditions are {show(pb)} = {x} "
                    f"and {show(pa)} = {y}. Multiplying the first "
                    f"equality by {k} gives {show(pa)} = {k * x}. "
                    f"That same expression cannot equal both {k * x} "
                    f"and {y}, so no assignment satisfies the two "
                    f"conditions."
                )
                out.append(
                    dict(
                        kind="incompatible_equalities",
                        score=52 + bool(command) + bool(scaled),
                        units=unique(clean),
                        required=unique([v, u, terminal]),
                        operation=command or u,
                        intermediate=scaled or u,
                        terminal=terminal,
                        body=body,
                    )
                )
            equations.append((i, u, a, y))
        product = re.search(
            r"(?<![a-z])([a-z])\s*(?:\*|times)?\s*([a-z])\s*(?:equals|=)\s*([a-z])\s*(?:\*|times)?\s*([a-z])(?![a-z])",
            u["text"],
            re.I,
        )
        if not product or DENIED.search(u["text"]) or u["text"].rstrip().endswith("?"):
            continue
        prefix = u["text"][: product.start()].strip()
        tail = u["text"][product.end() :].strip(" .!")
        if tail or (
            prefix
            and not re.search(
                r"\b(?:given|suppose|assume|that|if|where|have|obtain)$", prefix, re.I
            )
        ):
            continue
        cases = "".join(product.groups())
        if not (cases.islower() or cases.isupper()):
            continue
        x, b, y, c = [s.upper() for s in product.groups()]
        left = x == y and b != c
        right = b == c and x != y
        if not (left or right):
            continue
        k = x if left else b
        v = b if left else x
        w = c if left else y
        local = [z for z in us[i + 1 :] if z["start_ms"] - u["end_ms"] <= 95000]
        split = next((j for j, z in enumerate(local) if RESET.search(z["text"])), len(local))
        local = local[:split]
        command = next(
            (
                z
                for z in local
                if re.search(
                    r"\bmultipl\w* both sides.{0,35}\b" + k + r" inverse\b", z["text"], re.I
                )
            ),
            None,
        )
        assoc = next(
            (z for z in local if re.search(r"\b(?:associativ\w*|regroup\w*)\b", z["text"], re.I)),
            None,
        )
        order = (
            k + r" inverse (?:multiplied by|times) " + k
            if left
            else k + r" (?:multiplied by|times) " + k + r" inverse"
        )
        cancel = next(
            (
                z
                for z in local
                if re.search(r"\b" + order + r"\b", z["text"], re.I)
                and re.search(r"\bidentity\b", z["text"], re.I)
            ),
            None,
        )
        neutral = next(
            (
                z
                for z in local
                if re.search(
                    r"\b(?:does not|doesn.t) change|leaves? .{1,30} unchanged\b", z["text"], re.I
                )
                and re.search(
                    r"\b(?:identity|when it multiplies|multiplication by it)\b", z["text"], re.I
                )
            ),
            None,
        )
        cond = next(
            (
                z
                for z in local
                if re.search(r"\b" + k + r" inverse exists\b", z["text"], re.I)
                and not z["text"].endswith("?")
            ),
            None,
        )
        if not all([command, cond, assoc, cancel, neutral]):
            continue
        if not command["start_ms"] <= cancel["start_ms"] <= neutral["start_ms"]:
            continue
        committed = [
            q
            for q in local
            if q["start_ms"] <= max(neutral["start_ms"], cond["start_ms"], assoc["start_ms"])
        ]
        if any(DENIED.search(q["text"]) for q in committed):
            continue
        opposite = "right" if left else "left"
        if re.search(
            r"\bon (?:the )?" + opposite + r"\b|\bfrom (?:the )?" + opposite + r"\b",
            command["text"],
            re.I,
        ):
            continue
        base1 = x + b
        base2 = y + c
        inner = k + "⁻¹" + k if left else k + k + "⁻¹"
        first = f"{k}⁻¹({base1}) = {k}⁻¹({base2})" if left else f"({base1}){k}⁻¹ = ({base2}){k}⁻¹"
        regroup = f"({inner}){v} = ({inner}){w}" if left else f"{v}({inner}) = {w}({inner})"
        body = (
            f"Given {base1} = {base2} and the inverse of {k}, multiply both sides on the "
            + ("left" if left else "right")
            + (
                f": {first}. Associativity gives {regroup}. "
                f"The inverse product is the identity, which "
                f"leaves each factor unchanged, so {v} = {w}."
            )
        )
        out.append(
            dict(
                kind="reversible_operation",
                score=53,
                units=unique([u, command, cond, assoc, cancel, neutral]),
                operation=assoc,
                intermediate=cancel,
                terminal=neutral,
                body=body,
            )
        )
    return out
