"""Check small spoken polynomial and component calculations without evaluating source code."""

import re
from collections import Counter
from math import prod

NUM = "zero one two three four five six seven eight nine ten eleven twelve".split()
ORD = (
    "zeroth first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth"
).split()
NUMBERS = {v: str(i) for i, v in enumerate(NUM)}
ORDINALS = {v: str(i) for i, v in enumerate(ORD)}
RESET = re.compile(
    r"\b(?:another|different|new|next|second|other) "
    r"(?:case|example|problem|function|object|model|"
    r"sample|vector|quantity|experiment|exercise)\b|"
    r"\b(?:switch(?:ing)? to|replace (?:it|this|"
    r"that) with|instead suppose|alternatively|what "
    r"if|counterexample|I misspoke|correction|I "
    r"meant)\b",
    re.I,
)
HYP = re.compile(
    r"\b(?:if instead|might|perhaps|could have|would "
    r"have|might have|not equal|is not|do not use|"
    r"incorrect|wrong|hypothetical)\b",
    re.I,
)


def tokens(raw):
    s = raw.lower().replace("−", "-").replace("×", "*")
    s = re.sub(
        r"\b(?:to the|raised to (?:the )?)\s*(" + ("|".join(ORDINALS)) + r")\b",
        lambda m: "^" + ORDINALS[m[1]],
        s,
    )
    s = re.sub(r"\b(?:squared|cubed)\b", lambda m: "^" + ("2" if m[0] == "squared" else "3"), s)
    s = re.sub(r"\b(?:" + ("|".join(NUMBERS)) + r")\b", lambda m: NUMBERS[m[0]], s)
    for a, b in [("plus", "+"), ("minus", "-"), ("times", "*")]:
        s = re.sub(r"\b" + a + r"\b", b, s)
    return s.strip(" \t.,?!")


def polynomial(raw):
    expr = tokens(raw)
    if not re.fullmatch(r"[a-z0-9*^+\-\s]{1,130}", expr):
        return
    if re.search(r"[a-z]{2,}", expr):
        return
    expr = expr.replace(" ", "")
    terms = re.findall(r"[+-]?[^+-]+", expr)
    if not terms or "".join(terms) != expr or len(terms) > 9:
        return
    result = {}
    for term in terms:
        m = re.fullmatch(r"([+-]?)(\d{0,3})(.*)", term)
        sign = -1 if m[1] == "-" else 1
        coef = int(m[2] or 1) * sign
        factors = m[3].lstrip("*")
        vs = re.findall(r"([a-z])(?:\^(\d{1,2}))?\*?", factors)
        if "".join(a + ("^" + b if b else "") for a, b in vs) != factors.replace("*", ""):
            return
        if any(int(b or 1) > 15 for a, b in vs) or len(vs) > 5:
            return
        if not vs and not m[2]:
            return
        exps = Counter()
        for a, b in vs:
            exps[a] += int(b or 1)
        key = tuple(sorted(exps.items()))
        result[key] = result.get(key, 0) + coef
    return {k: v for k, v in result.items() if v}


def fmt(poly):
    result = ""
    for monomial, c in poly.items():
        mon = "".join(x + ("^" + str(v) if v != 1 else "") for x, v in monomial if v)
        value = ("" if mon and abs(c) == 1 else str(abs(c))) + mon
        result += ((" − " if c < 0 else " + ") if result else ("−" if c < 0 else "")) + value
    return result or "0"


def diff(p, var):
    derived = {}
    for mon, c in p.items():
        powers = dict(mon)
        k = powers.get(var, 0)
        if k:
            if k == 1:
                del powers[var]
            else:
                powers[var] = k - 1
            key = tuple(sorted(powers.items()))
            derived[key] = derived.get(key, 0) + k * c
    return {k: v for k, v in derived.items() if v}


def repair(p, var, d):
    candidates = []
    for target in p:
        if var not in dict(target):
            continue
        for exponent in range(1, 16):
            key = tuple(sorted(dict(dict(target), **{var: exponent}).items()))
            if key in p:
                continue
            q = {key if m == target else m: k for m, k in p.items()}
            if diff(q, var) == d:
                candidates.append(q)
    return candidates[0] if len(candidates) == 1 else None


def compatible(units, a, b, window):
    return (
        0 < b["start_ms"] - a["start_ms"] <= window
        and not any(
            RESET.search(u["text"]) for u in units if a["start_ms"] < u["start_ms"] <= b["start_ms"]
        )
        and not HYP.search(a["text"])
        and not HYP.search(b["text"])
    )


def infer(units, context=None):
    units = sorted(units, key=lambda v: v["start_ms"])
    context = units if context is None else context
    events = []
    functions = []
    derivs = []
    vectors = []
    positions = []
    for u in units:
        text = u["text"]
        correction = re.search(
            r"\b(?:I|we) (?:just |previously |earlier )?said\s+(.{3,90}?)[,;.]\s*(?:but\s+)?(?:I|"
            r"we) (?:meant|should have said)\s+(.{3,110}?)[.!]?$",
            text,
            re.I,
        )
        if correction and not HYP.search(text):
            before, after = (v.strip(" \t\"'") for v in correction.groups())
            if before.casefold() != after.casefold():
                matches = [
                    z
                    for z in units
                    if 0 < u["start_ms"] - z["end_ms"] < 60000
                    and re.search(r"(?<!\w)" + re.escape(before) + r"(?!\w)", z["text"], re.I)
                    and not HYP.search(z["text"])
                    and not any(
                        RESET.search(v["text"])
                        for v in context
                        if z["end_ms"] <= v["start_ms"] < u["start_ms"]
                    )
                ]
                if len(matches) == 1:
                    events.append(
                        dict(
                            kind="explicit_correction",
                            at=matches[0],
                            witness=[u],
                            body="The speaker explicitly revises this wording from “"
                            + before
                            + "” to “"
                            + after
                            + "”.",
                            formula=None,
                        )
                    )
        # Only declared functions with explicit independent arguments are suitable for
        # calculus consistency checks.
        m = re.search(
            r"\b([a-z])\s*(?:of\s+|\()([a-z])(?:\s*,\s*|\s+and\s+)([a-z])\s*\)?\s*(?:is|equals|=)\s+(.+?)[.]?$",
            text,
            re.I,
        )
        if m and not HYP.search(text):
            p = polynomial(m[4])
            if p and len(p) >= 2:
                names = {m[1].lower()}
                alias = re.search(
                    r"\b([a-z])\s+(?:equals|is)\s+" + re.escape(m[1]) + r"\s+of\b", text, re.I
                )
                if alias:
                    names.add(alias[1].lower())
                functions.append((u, names, [m[2].lower(), m[3].lower()], p))
        pos = re.search(
            r"\b(?:at|the) (?:the )?point\s+(-?\d+)\s*(?:comma|,)\s*(-?\d+)\b", text, re.I
        )
        if pos:
            positions.append((u, (int(pos[1]), int(pos[2]))))
        m = re.search(
            r"\b(?:partial(?: derivative)?|derivative) of "
            r"([a-z]) with respect to ([a-z]) (?:is|equals)\s+(.+?)[.]?$",
            text,
            re.I,
        )
        if m:
            name, var = m[1].lower(), m[2].lower()
            d = polynomial(m[3])
            if not d:
                continue
            matched = [
                f
                for f in functions
                if name in f[1] and var in f[2] and compatible(context, f[0], u, 200000)
            ]
            if not matched:
                continue
            f = matched[-1]
            derivs.append((u, f, var, d))
            if diff(f[3], var) == d:
                continue
            q = repair(f[3], var, d)
            if q:
                events.append(
                    dict(
                        kind="power",
                        at=f[0],
                        witness=[u],
                        body=(
                            "The spoken expression conflicts with the later "
                            "derivative with respect to "
                        )
                        + var
                        + ". If the later calculation is used, changing one exponent gives "
                        + fmt(q)
                        + ", whose derivative is "
                        + fmt(d)
                        + ".",
                        formula=fmt(q),
                    )
                )
        comp = re.search(
            r"\b(?:vector|components?(?: are)?)\s+(-?\d+)\s*([a-z])\s+(plus|"
            r"minus)\s+(\d+)\s*([a-z])\b",
            text,
            re.I,
        )
        if comp and comp[2].lower() != comp[5].lower():
            vectors.append(
                (
                    u,
                    (int(comp[1]), int(comp[4]) * (1 if comp[3].lower() == "plus" else -1)),
                    (comp[2], comp[5]),
                )
            )
        norm = re.search(
            r"\b(?:magnitude|length|norm) of (?:this|that|"
            r"the same)\b.{0,75}?square root of (\d+) squared "
            r"plus (\d+) squared",
            text,
            re.I,
        )
        if not norm:
            continue
        values = (int(norm[1]), int(norm[2]))
        matches = [v for v in vectors if compatible(context, v[0], u, 45000)]
        if len(matches) != 1:
            continue
        old, said, axes = matches[0]
        if sum(x * x for x in said) == sum(x * x for x in values):
            continue
        body = (
            "The spoken components and the subsequent magnitude "
            "calculation disagree. The magnitude calculation "
            "uses component magnitudes " + str(values[0]) + " and " + str(values[1]) + "."
        )
        proof = [u]
        # Partial derivatives give signed components only for a vector explicitly identified
        # as a gradient.
        gradient_ref = re.search(
            r"\b(?:gradient(?: vector)?|vector of (?:the )?(?:first )?partial derivatives)\b",
            u["text"],
            re.I,
        )
        if derivs and gradient_ref:
            latest = derivs[-1][1]
            by_var = {
                v: (z, d)
                for z, f, v, d in derivs
                if f is latest and compatible(context, z, old, 110000)
            }
            pts = [
                (z, p)
                for z, p in positions
                if latest[0]["start_ms"] < z["start_ms"] < old["end_ms"]
            ]
            if len(by_var) == 2 and pts and len(set(p for _, p in pts)) == 1:
                pos, pair = pts[-1]
                mapping = dict(zip(latest[2], pair, strict=True))

                def value(d, mapping=mapping):
                    return sum(c * prod(mapping[x] ** e for x, e in k) for k, c in d.items())

                if all(all(x in mapping for k in d for x, e in k) for _, d in by_var.values()):
                    ev = tuple(value(by_var[x][1]) for x in latest[2])
                    if tuple(map(abs, ev)) == values:
                        display = (
                            str(ev[0])
                            + axes[0]
                            + (" + " if ev[1] >= 0 else " − ")
                            + str(abs(ev[1]))
                            + axes[1]
                        )
                        body += (
                            " Evaluating the two given partial derivatives at ("
                            + ", ".join(map(str, pair))
                            + ") gives "
                            + display
                            + "."
                        )
                        proof.extend([pos] + [by_var[x][0] for x in latest[2]])
        events.append(dict(kind="components", at=old, witness=proof, body=body, formula=None))
    return events


REP = re.compile(
    r"\b(?:definitions?|representation|formula|equation|expression|construct(?:ion)?|identit(?:y|ies)|theorem|law|notation)\b",
    re.I,
)
OP = re.compile(
    r"\b(?:numerator|denominator|scalar|vector|increment|difference|quotient|multiply|divid(?:ed|ing|e)|subtract|substitut(?:e|ion)|cancel|simplif(?:y|ied)|rearrange|isolat(?:e|ing)|factor|equal|means|compare|replace|limit|integral|sum|ratio|term|component|proportional|plus|minus|times|over|squared|root|product)\b",
    re.I,
)
LINK = re.compile(
    r"\b(?:because|represents?|means|read as|captures|"
    r"in terms of|expresses|in other words|is defined "
    r"as|interpret|stands for)\b",
    re.I,
)


def derivations(units):
    groups = []
    for i, u in enumerate(units):
        if not REP.search(u["text"]):
            continue
        w = [v for v in units[i : i + 19] if 0 <= v["start_ms"] - u["start_ms"] <= 42000]
        if len(w) < 3:
            continue
        kinds = {x.lower() for v in w for x in OP.findall(v["text"])}
        explanations = []
        for j, v in enumerate(w):
            if not LINK.search(v["text"]):
                continue
            if (
                v["text"].endswith("?")
                and j + 1 < len(w)
                and w[j + 1]["start_ms"] - v["end_ms"] < 2500
            ):
                v = w[j + 1]
            if not v["text"].endswith("?") and 6 <= len(v["text"].split()) <= 45:
                explanations.append(v)
        didactic = explanations
        symbols = [
            v for v in w if len(OP.findall(v["text"])) >= 2 and not v["text"].rstrip().endswith("?")
        ]
        if len(kinds) < 3 or not symbols or not didactic:
            continue
        distinctive = len({x.lower() for v in w for x in REP.findall(v["text"])})
        score = len(kinds) + min(3, len(didactic)) + min(3, len(symbols)) + min(2, distinctive)
        a = max(
            symbols, key=lambda v: (len(set(OP.findall(v["text"]))), len(OP.findall(v["text"])))
        )
        choices = [v for v in didactic if v != a] or didactic
        b = max(
            choices,
            key=lambda v: (
                bool(OP.search(v["text"])),
                abs(v["start_ms"] - a["end_ms"]) < 22000,
                min(len(v["text"].split()), 24) - 0.1 * max(0, len(v["text"].split()) - 24),
            ),
        )
        groups.append(
            dict(
                kind="derivation",
                score=score,
                at=a,
                witness=[b] if b != a else [],
                begin=u["start_ms"],
                end=w[-1]["end_ms"],
                body=a["text"] + (" " + b["text"] if b != a else ""),
            )
        )
    out = []
    for g in sorted(groups, key=lambda g: (-g["score"], g["begin"])):
        if all(abs(g["begin"] - p["begin"]) > 90000 for p in out):
            out.append(g)
    return out
