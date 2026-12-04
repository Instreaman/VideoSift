"""Small exact linear equalities over source-named numeric variables. No evaluation of input
code."""

import re
from bisect import bisect_left
from collections import Counter

NUM = dict(
    zip(
        (
            "zero one two three four five six seven eight nine ten eleven twelve "
            "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
        ).split(),
        map(str, range(21)),
        strict=False,
    )
)
ORD = dict(zip("first second third fourth fifth sixth".split(), range(1, 7), strict=False))
VAR = r"[a-z][0-9]{1,2}"
WORD = r"[a-z]+|[0-9]+|[=+*/−(),;.?\-]"
RESET = re.compile(
    (
        r"\b(?:incorrect|wrong|mistake|counterexample|hypothetical|suppose instead|"
        r"different (?:matrix|example|system|object|point|problem)|another (?:matrix|"
        r"system|example|problem)|new (?:example|system of equations)|changed (?:the )"
        r"?(?:system|matrix|example)|discard this|used to|set .{1,35} aside)\b"
    ),
    re.I,
)


def norm(text):
    words = re.findall(WORD, text.lower().replace("′", " prime ").replace("’", "'"))
    words = [
        NUM.get(
            w,
            {
                "minus": "-",
                "negative": "-",
                "−": "-",
                "plus": "+",
                "positive": "+",
                "times": "*",
                "equals": "=",
            }.get(w, w),
        )
        for w in words
    ]
    s = " ".join(words)
    s = re.sub(r"\b([a-z]) (?:sub )?(\d{1,2})\b", r"\1\2", s)
    return s.replace(" is equal to ", " = ").replace(" equal to ", " = ").replace(" is ", " = ")


def sound(u, v, pad=220):
    a = bisect_left(v.t, u["start_ms"] - pad)
    b = bisect_left(v.t, u["end_ms"] + pad)
    return " ".join(w[0] for w in v.ws[a:b])


def eqs(text):
    if re.search(r"[^\w\s=*,.?!;'’()_+−-]", text) or re.search(
        (
            r"\b(?:never|not|cannot|can't|whether|suppose|supposing|assuming|assume|if|"
            r"hypothetically|mistakenly|incorrectly|question)\b"
        ),
        text,
        re.I,
    ):
        return []
    expr = norm(text)
    atom = rf"(?:(?:\d{{1,2}}\s+(?:\*\s+)?)?{VAR})"
    form = rf"(?:[+-]\s+)?{atom}(?:\s+[+-]\s+{atom}){{0,6}}"
    result = []
    for p in re.finditer(rf"(?<![\w])(?P<l>{form})\s+=\s+(?P<r>{form})(?![\w])", expr):
        prior = expr[: p.start()].rstrip()
        later = expr[p.end() :].lstrip()
        # A complete asserted equality or a clause with an explicit conclusion.
        if prior and not re.search(r"(?:\bthat|\band|\bsee|\bso|\bthen|[,;.]|\bnamely)$", prior):
            continue
        if later and not re.match(
            r"^(?:[.,;]\s*)?(?:$|which (?:somehow )?tells me\b|you see\b|and$)", later
        ):
            continue
        if re.search(r"(?:[*/^=]|\d)\s*[+-]?$", prior) or re.match(r"[*/^=+-]|\d", later):
            continue

        def parse(t):
            out = Counter()
            for sign, n, v in re.findall(rf"([+-]?)\s*(?:(\d{{1,2}})\s+(?:\*\s+)?)?({VAR})", t):
                if v in out:
                    return ()
                out[v] = (-1 if sign == "-" else 1) * int(n or "1")
            return tuple(sorted(out.items()))

        left, r = parse(p["l"]), parse(p["r"])
        if left and r:
            result.append((left, r))
    return list(dict.fromkeys(result))


def equations(u, voices):
    if not u.get("proof") or RESET.search(u["text"]):
        return []
    base = eqs(u["text"])
    return [e for e in base if all(e in eqs(sound(u, v)) for v in voices)]


def singleton(terms):
    return terms[0][0] if len(terms) == 1 and terms[0][1] == 1 else None


def fmt_var(v):
    return v.translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉"))


def show(row):
    out = ""
    for v, c in sorted(dict(row).items()):
        if not c:
            continue
        out += (" − " if c < 0 else " + ") if out else ("−" if c < 0 else "")
        out += (str(abs(c)) if abs(c) != 1 else "") + fmt_var(v)
    return out or "0"


def command(t):
    ordinal = "|".join(ORD)
    s = " ".join(re.findall(r"[a-z]+|\d+", t.lower()))
    op = re.search(
        (
            rf"\breplace (?:the )?({ordinal}) (?:row|equation) (?:by|with) (?:the )?\1(?: "
            r"(?:row|equation))? (minus|plus) (twice|thrice|(?:[a-z]+|\d+) times) (?:the )"
            rf"?({ordinal})\b"
        ),
        s,
    )
    if not op:
        return
    factor = {"twice": 2, "thrice": 3}.get(op[3])
    if not factor:
        factor = (
            int(NUM.get(op[3].split()[0], op[3].split()[0]))
            if NUM.get(op[3].split()[0], op[3].split()[0]).isdigit()
            else None
        )
    if factor and ORD[op[1]] != ORD[op[4]]:
        return ORD[op[1]], ORD[op[4]], factor * (-1 if op[2] == "minus" else 1)


def locate(cards, u):
    hits = [
        v
        for v in cards
        if v["text"].splitlines().count(u["text"]) == 1
        and any(s["start_ms"] <= u["start_ms"] < u["end_ms"] <= s["end_ms"] for s in v["_sources"])
    ]
    return hits[0] if len(hits) == 1 else None


def events(rows, cards, voices):
    equations_by_id = [equations(q, voices) for q in rows]
    results = []
    for i, u in enumerate(rows):
        if not equations_by_id[i] or not (card := locate(cards, u)):
            continue
        for left, new in equations_by_id[i]:
            name = singleton(left)
            if not name or len(new) < 1:
                continue
            found = []
            for j in range(i - 1, -1, -1):
                cmd = rows[j]
                if u["start_ms"] - cmd["end_ms"] > 80000:
                    break
                rule = command(cmd["text"])
                if (
                    not rule
                    or not all(command(sound(cmd, v)) == rule for v in voices)
                    or int(name[1:]) != rule[0]
                ):
                    continue
                eliminate = name[0] + str(rule[1])
                scale = rule[2]
                past = [k for k in range(j) if cmd["start_ms"] - rows[k]["end_ms"] <= 240000]
                for k in past:
                    for old_l, old_r in equations_by_id[k]:
                        if dict(old_l) != {name: 1, eliminate: -scale}:
                            continue
                        for pivot_index in range(k + 1, min(len(rows), i + 4)):
                            if u["start_ms"] + 16000 < rows[pivot_index]["start_ms"]:
                                break
                            for pivot, pivot_r in equations_by_id[pivot_index]:
                                if (
                                    singleton(pivot) != eliminate
                                    or name in dict(pivot_r)
                                    or eliminate in dict(pivot_r)
                                ):
                                    continue
                                coef = Counter(dict(old_r))
                                coef.update({v: scale * c for v, c in pivot_r})
                                expected = {v: c for v, c in coef.items() if c}
                                if not expected or len(set(dict(new)) | set(expected)) > 7:
                                    continue
                                differences = [
                                    v
                                    for v in set(dict(new)) | set(expected)
                                    if dict(new).get(v, 0) != expected.get(v, 0)
                                ]
                                if len(differences) != 1 or not set(expected) & set(dict(new)):
                                    continue
                                if any(
                                    RESET.search(z["text"])
                                    for z in rows[k : max(i, pivot_index) + 1]
                                ):
                                    continue
                                found.append(
                                    (
                                        tuple(sorted(expected.items())),
                                        k,
                                        pivot_index,
                                        j,
                                        old_l,
                                        old_r,
                                        pivot,
                                        pivot_r,
                                        differences[0],
                                    )
                                )
            if not found or len({q[0] for q in found}) != 1:
                continue
            expect, k, pivot_index, j, ol, orr, pl, pr, diff = max(
                found, key=lambda q: (q[2] >= i, q[1], q[2])
            )
            # When available, the unchanged pivot has to agree before and after the operation.
            prior_pivots = {
                rhs
                for k2 in range(k + 1, i)
                for lhs, rhs in equations_by_id[k2]
                if singleton(lhs) == singleton(pl)
            }
            if not prior_pivots or prior_pivots != {pr}:
                continue
            text = (
                f"{show(ol)} = {show(orr)} and {show(pl)} = {show(pr)} give {show(left)} "
                f"= {show(expect)} by substitution. The spoken {fmt_var(diff)} "
                "coefficient differs."
            )
            units = list(
                {z["start_ms"]: z for z in [rows[k], rows[j], u, rows[pivot_index]]}.values()
            )
            results.append(
                dict(
                    kind="checked_elimination_coefficient",
                    card=card["knowledge_item_id"],
                    old_text=u["text"],
                    new_text=text,
                    new_question="What follows by substitution?",
                    anchor=u,
                    units=units,
                    picture_units=[rows[pivot_index], u],
                    require_picture=True,
                    spans=[
                        dict(start_ms=u["start_ms"], end_ms=u["end_ms"], role="coefficient reading")
                    ],
                )
            )
    return results, equations_by_id
