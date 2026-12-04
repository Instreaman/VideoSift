"""Check a claimed rearrangement of a spoken scalar equality over repeated, opaque quantities."""

import re
from bisect import bisect_left
from collections import Counter
from fractions import Fraction

NUMBER = dict(
    zip(("one two three four five six seven eight nine ten").split(), range(1, 11), strict=False)
)
NUMBER.update(twice=2, thrice=3)
WORD = re.compile(r"[a-z]+(?:'[a-z]+)?|\d+|[^\w\s]", re.I)
GUARD = re.compile(
    r"\b(?:not true|not equal|not the same|incorrect|"
    r"mistake|do not use|don't use|counterexample|"
    r"cannot solve|can't solve|redefine|new (?:variable|"
    r"case|example)|switch(?:ing)? (?:to|the sign)|"
    r"reverse (?:the |its )?sign|(?:opposite|reversed) "
    r"(?:orientation|convention|definition)|only "
    r"when|equals? zero here)\b",
    re.I,
)
RECALL = re.compile(
    r"\b(?:this|that|the preceding|the previous) "
    r"(?:particular |algebraic )?(?:result|expression|"
    r"formula|rearrangement)\b",
    re.I,
)
BASE = re.compile(r"^(.+?)\s+(?:is equal to|equals?|=)\s+(.+)$", re.I)
ANSWER = re.compile(
    r"^(?:(?:that|hence|therefore|thus|so|then)\s+)*(.{1,45}?)\s+(?:is "
    r"equal to|equals?|is|=)\s+(.+?),?\s+all divided "
    r"by\s+([a-z]+|[0-9]+)$",
    re.I,
)
ALIAS = re.compile(r"\b(?:define|denote|call)\s+(.{1,45}?)\s+(?:to be|as)\s+(.+)$", re.I)


def clean(s):
    return " ".join(
        w.lower() for w in WORD.findall(s.strip().rstrip(".,;!")) if w.lower() not in ("the", ",")
    )


def integer(n):
    if n in NUMBER:
        return NUMBER[n]
    return int(n) if n.isdecimal() and 0 < len(n) <= 3 else None


def audio_tokens(s):
    return [
        str(NUMBER.get(w, w)) for w in re.findall(r"[a-z]+(?:'[a-z]+)?|\d+|[=+*/^<>−]", s.lower())
    ]


def audible(unit, voices):
    expected = audio_tokens(unit["text"])
    if not expected or len(voices) != 2:
        return False
    for v in voices:
        a = max(0, bisect_left(v.t, unit["start_ms"] - 1000) - 1)
        b = bisect_left(v.t, unit["end_ms"] + 1000)
        heard = [t for word, *_ in v.ws[a:b] for t in audio_tokens(word)]
        if (
            sum(
                heard[j : j + len(expected)] == expected
                for j in range(len(heard) - len(expected) + 1)
            )
            != 1
        ):
            return False
    return True


def original_phrase(key, *sources):
    expected = key.split()
    for raw in sources:
        tokens = [m for m in WORD.finditer(raw) if m.group().lower() not in ("the", ",")]
        for j in range(len(tokens) - len(expected) + 1):
            if [m.group().lower() for m in tokens[j : j + len(expected)]] == expected:
                return raw[tokens[j].start() : tokens[j + len(expected) - 1].end()]
    return None


def replace_exact(text, quantity, substitute):
    return re.sub(r"(?<!\S)" + re.escape(quantity) + r"(?!\S)", lambda _: substitute, text)


def simple_sum(s):
    """Parse only a sum of signed, opaque names. Products inside a name are not expanded."""
    if not s or any(c in s for c in "()[]/;=<>¿?"):
        return None
    chunks = re.split(r"(?:^| )(plus|minus)(?: |$)", s)
    if any(
        c in ("plus", "minus") and (j + 1 == len(chunks) or not chunks[j + 1].strip())
        for j, c in enumerate(chunks)
    ):
        return None
    values = Counter()
    sign = 1
    for item in chunks:
        item = item.strip()
        if not item:
            continue
        if item in ("plus", "minus"):
            sign = 1 if item == "plus" else -1
            continue
        words = item.split()
        coeff = integer(words[0])
        if coeff and len(words) > 1:
            words = words[1:]
            if words and words[0] == "times":
                words = words[1:]
        else:
            coeff = 1
        atom = " ".join(words)
        if not atom or len(words) > 20 or not re.fullmatch(r"[a-z0-9 ]+", atom):
            return None
        values[atom] += sign * coeff
        sign = 1
    return {k: Fraction(v) for k, v in values.items() if v}


def comparison(left, rhs, target, name, proposed, denom):
    """Substitute the explicitly defined name; solve its coefficient exactly."""
    line, q = clean(left), clean(target)
    if not line or not q or line == q or len(line.split()) > 13:
        return None
    marker, subject = "originalleftoperand", "solvedscalaroperand"
    if marker in " ".join((left, rhs, target, proposed)) or subject in " ".join(
        (left, rhs, target, proposed)
    ):
        return None
    base = clean(rhs)
    if name:
        definition = clean(name)
        if not definition or base == replace_exact(base, definition, subject):
            return None
        base = replace_exact(base, definition, subject)
    base = replace_exact(base, q, subject)
    base = replace_exact(base, line, marker)
    if base.split().count(subject) != 1 or base.split().count(marker):
        return None
    proposed = clean(proposed)
    d = integer(denom.lower())
    if not d or not 0 < d <= 999 or proposed.count(marker) or proposed.count(subject):
        return None
    proposed = replace_exact(proposed, line, marker)
    if proposed.split().count(marker) != 1:
        return None
    a = simple_sum(base)
    b = simple_sum(proposed)
    if not a or not b or not (coefficient := a.pop(subject, None)) or not a:
        return None
    # Deliberately accept only exact reversal of every term, with the same independent atoms.
    expected = {marker: 1 / coefficient} | {k: -v / coefficient for k, v in a.items()}
    observed = {k: v / d for k, v in b.items()}
    if expected != {k: -v for k, v in observed.items()}:
        return None
    names = {k: (left if k == marker else original_phrase(k, rhs, proposed)) for k in expected}
    if not all(names.values()):
        return None
    ordered = sorted(expected, key=lambda k: expected[k] < 0)
    expression = ""
    for k in ordered:
        n = expected[k] * d
        if n.denominator != 1:
            return None
        op = (" − " if expression else "−") if n < 0 else (" + " if expression else "")
        expression += op + (str(abs(n)) + " × " if abs(n) != 1 else "") + "(" + names[k] + ")"
    return dict(
        consistent=False,
        reversal=True,
        atom_count=len(expected),
        solved=f"{target} = ({expression}) / {d}",
        base_coefficient=str(coefficient),
        denominator=d,
    )


def events(units, cards, voices):
    ordered = sorted(units, key=lambda v: v["start_ms"])
    proposals = []
    for i, last in enumerate(ordered):
        tail = last["text"].strip().rstrip(".!")
        m = ANSWER.fullmatch(tail)
        if not m or GUARD.search(tail) or not last.get("proof") or not audible(last, voices):
            continue
        target, proposed, num = m.groups()
        name = clean(target)
        prior = [u for u in ordered[:i] if 0 <= last["start_ms"] - u["end_ms"] <= 110000]
        commands = [
            u
            for u in prior
            if re.search(
                r"\b(?:solve|solving|isolate|isolating)\s+for\s+" + re.escape(name) + r"\b",
                clean(u["text"]),
            )
            and audible(u, voices)
        ]
        if not commands:
            continue
        matches = []
        for earlier in prior:
            seq = earlier["text"].strip().rstrip(".!")
            initial = BASE.fullmatch(seq)
            if (
                not initial
                or GUARD.search(seq)
                or not earlier.get("proof")
                or len(initial[1].split()) > 14
                or not audible(earlier, voices)
            ):
                continue
            if not any(u["start_ms"] >= earlier["end_ms"] for u in commands):
                continue
            if any(GUARD.search(u["text"]) for u in prior if earlier["start_ms"] <= u["start_ms"]):
                continue
            options = [(None, None)]
            for u in reversed(ordered[:i]):
                gap = earlier["start_ms"] - u["end_ms"]
                if gap < 0:
                    continue
                if gap > 420000:
                    break
                found = ALIAS.search(u["text"])
                if (
                    not found
                    or clean(found[1]) != name
                    or GUARD.search(u["text"])
                    or not u.get("proof")
                    or not audible(u, voices)
                ):
                    continue
                if any(
                    GUARD.search(v["text"])
                    and re.search(
                        r"\bredefin|convention|new (?:variable|case|example)", v["text"], re.I
                    )
                    for v in ordered
                    if u["end_ms"] < v["start_ms"] < earlier["start_ms"]
                ):
                    continue
                options.append((u, found[2]))
                break
            for witness, definition in options:
                result = comparison(initial[1], initial[2], target, definition, proposed, num)
                if result:
                    matches.append((earlier, witness, result))
        if len(matches) != 1:
            continue
        earlier, witness, result = matches[0]
        command = next(u for u in commands if u["start_ms"] >= earlier["end_ms"])
        echo = None
        for u in ordered[i + 1 :]:
            if u["start_ms"] - last["end_ms"] > 42000 or GUARD.search(u["text"]):
                break
            if RECALL.search(u["text"]) and re.search(
                r"(?<!\w)" + re.escape(name) + r"(?!\w)", clean(u["text"])
            ):
                echo = u
                break
        for card in cards:
            lines = [v for v in card["text"].splitlines() if v == last["text"]]
            if len(lines) != 1:
                continue
            support = [v for v in (witness, earlier, command, last, echo) if v]
            notice = (
                "The solved expression in this passage has "
                "its sign reversed. Use the preceding equality "
                "when calculating."
            )
            replacement = (
                "The film gives this rearrangement with the numerator's sign reversed: “"
                + last["text"]
                + "” "
                "Algebraically rearranging the preceding equality gives " + result["solved"] + "."
            )
            proposals.append(
                dict(
                    kind="opposite_sign_dispute",
                    card=card["knowledge_item_id"],
                    anchor=last,
                    units=support,
                    old_text=lines[0],
                    new_text=replacement,
                    spans=[
                        dict(start_ms=v["start_ms"], end_ms=v["end_ms"], role=k)
                        for v, k in (
                            (earlier, "starting equality"),
                            (last, "disputed rearrangement"),
                        )
                    ],
                    caption_notice=dict(
                        start_ms=last["start_ms"], end_ms=(echo or last)["end_ms"], text=notice
                    ),
                    algebra=result,
                )
            )
    return proposals
