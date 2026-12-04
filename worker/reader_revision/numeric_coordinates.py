"""Check named coordinates against affine equations and an independently repeated tuple."""

import re
from bisect import bisect_left

from .numeric_affine import RESET, VAR, fmt_var, locate, norm, show, singleton, sound

INT = r"[+-]?\s*\d{1,3}"
TUPLE = re.compile(r"\(\s*([-+]?\d{1,3}(?:\s*,\s*[-+]?\d{1,3}){1,4})\s*\)")
SHIFT = re.compile(
    (
        r"\b(?:another point|a different point|a new point|instead let|different example|"
        r"different (?:coordinate|input|output) system|set .{1,40} aside|start over|a "
        r"student|mistakenly proposed)\b"
    ),
    re.I,
)


def numbers(t):
    return tuple(int(z.replace(" ", "")) for z in re.findall(INT, t))


def tuple_text(values):
    return "(" + ", ".join(str(v).replace("-", "−") for v in values) + ")"


def flow(rows):
    return not any(RESET.search(x["text"]) or SHIFT.search(x["text"]) for x in rows)


def numeric_sound(voice, caption, values):
    """Merged ASR digits are allowed only for values independently fixed by arithmetic."""
    pat = TUPLE.search(caption["text"])
    if not pat or numbers(pat[1]) != tuple(values):
        return

    def canon(t):
        return "".join(re.findall(r"[a-z]+|\d+|[+\-]", norm(t)))

    want = canon(caption["text"])
    a = bisect_left(voice.t, caption["start_ms"] - 800)
    b = bisect_left(voice.t, caption["end_ms"] + 600)
    hits = []
    for i in range(a, b):
        for j in range(i + 1, min(b, i + 35) + 1):
            if canon(" ".join(q[0] for q in voice.ws[i:j])) == want:
                hits.append((voice.ws[i][1], voice.ws[j - 1][2]))
    return hits[0] if len(hits) == 1 else None


def cue_unit(cue, values, voices):
    hits = [numeric_sound(v, cue, values) for v in voices]
    if (
        not all(hits)
        or max(t[0] for t in hits) - min(t[0] for t in hits) > 400
        or max(t[1] for t in hits) - min(t[1] for t in hits) > 400
    ):
        return
    return dict(
        start_ms=min(t[0] for t in hits),
        end_ms=max(t[1] for t in hits),
        text=cue["text"],
        proof=(
            "two_original_audio_clocks_and_caption_with_numerals_disambiguated_by_source_equations"
        ),
    )


def centers(t, template=False):
    if re.search(
        r"\d[.]\d|[%$^=/]|\b(?:not|never|whether|cannot|falsely|incorrectly)\b",
        t.replace("=", " equals "),
        re.I,
    ):
        return
    s = norm(t)
    if template:
        r = r"\b([a-z])\s+\*\s+(?:\(\s*)?([a-z])\s+-\s+([a-z]\d+)\b"
        hits = list(re.finditer(r, s))
        found = [h.groups() for h in hits]
        if hits and re.search(r"[+*/=−-]\s*$", s[: hits[0].start()]):
            return
        if not re.search(r"(?:(?:[a-z]\d+)\s*(?:\)\s*)?)= 0(?:\s+(?:=|[.,;])|$)", s):
            return
        if len(found) < 2 or any(b != c[0] for _, b, c in found):
            return
        if len({c for a, b, c in found}) != len(found):
            return
        return [c for a, b, c in found]
    r = r"\b(\d{1,2})\s+\*\s+(?:\(\s*)?([a-z])\s+([+-])\s+(\d{1,3})\b"
    hits = list(re.finditer(r, s))
    if hits and re.search(r"[+*/=−-]\s*$", s[: hits[0].start()]):
        return
    if len(hits) < 2 or len({m[2] for m in hits}) != len(hits):
        return
    if any(
        s[a.end() : b.start()].strip(" ()") not in ("+", ", +")
        for a, b in zip(hits, hits[1:], strict=False)
    ):
        return
    suffix = s[hits[-1].end() :].strip(" ()")
    if suffix not in ("", ".", "= 0", "= 0 .", ") = 0 ."):
        return
    return (
        tuple(m[2] for m in hits),
        tuple(int(m[4]) * (1 if m[3] == "-" else -1) for m in hits),
        tuple(m[0] for m in hits),
    )


def declared(t):
    s = norm(t)
    m = re.search(
        r"\b((?:"
        + VAR
        + (
            r"\s*(?:,\s*)?(?:and\s+)?){2,5})(?:are played by|are given by|are "
            r"respectively|are represented by)\s*(.+)"
        ),
        s,
    )
    if not m:
        return
    names = re.findall(VAR, m[1])
    vals = re.match(r"(?:[+-]?\s*\d{1,3}\s*(?:,\s*)?(?:and\s+)?){2,5}", m[2])
    if not vals:
        return
    num = numbers(vals[0])
    return (names, num) if len(names) == len(num) and len(set(names)) == len(num) else None


def point_events(rows, cards, voices, cues):
    result = []
    for j, base in enumerate(rows):
        concrete = centers(base["text"])
        if not concrete or not all(
            (h := centers(sound(base, v))) and h[:2] == concrete[:2] for v in voices
        ):
            continue
        var, vals, forms = concrete
        before = [
            u
            for u in rows[:j]
            if 0 <= base["start_ms"] - u["end_ms"] <= 120000 and centers(u["text"], True)
        ]
        templates = [q for q in before if tuple(v[0] for v in centers(q["text"], True)) == var]
        if not templates:
            continue
        template = templates[-1]
        names = centers(template["text"], True)
        if not all(centers(sound(template, v), True) == names for v in voices):
            continue
        for i in range(j + 1, min(len(rows) - 1, j + 10)):
            a, b = rows[i : i + 2]
            if b["start_ms"] - a["end_ms"] > 1500 or a["start_ms"] - base["end_ms"] > 27000:
                continue
            spoken = declared(a["text"] + " " + b["text"])
            if (
                not spoken
                or spoken[0] != names
                or sum(x != y for x, y in zip(spoken[1], vals, strict=False)) != 1
            ):
                continue
            if not all(
                declared(sound(dict(start_ms=a["start_ms"], end_ms=b["end_ms"]), v)) == spoken
                for v in voices
            ):
                continue
            match = [
                q
                for q in cues
                if b["end_ms"] <= q["start_ms"] < b["end_ms"] + 35000
                and re.search(
                    r"\b(?:passes through|goes through|contains) (?:the )?point\b", q["text"], re.I
                )
                and (m := TUPLE.search(q["text"]))
                and numbers(m[1]) == vals
            ]
            if len(match) != 1 or not (repeat := cue_unit(match[0], vals, voices)):
                continue
            around = [q for q in rows if template["start_ms"] <= q["start_ms"] <= repeat["end_ms"]]
            if not flow(around):
                continue
            if not re.search(
                r"\b(?:line|plane|equation|locus|surface)\b", template["text"], re.I
            ) and not re.search(r"= 0(?: \.|$)", norm(base["text"])):
                continue
            card = locate(cards, b)
            if not card:
                continue
            diff = next(
                idx for idx, (x, y) in enumerate(zip(spoken[1], vals, strict=False)) if x != y
            )
            marker = var[diff] + (" − " if vals[diff] >= 0 else " + ") + str(abs(vals[diff]))
            text = (
                f"The reference point is {tuple_text(vals)}. The earlier reading gives "
                f"{spoken[1][diff]} for {fmt_var(names[diff])}; the offset {marker} and "
                f"the later point statement give {vals[diff]}."
            )
            photos = [
                q for q in rows if repeat["end_ms"] - 300 <= q["start_ms"] < repeat["end_ms"] + 2000
            ]
            units = [template, base, a, b, repeat, *photos[:1]]
            result.append(
                dict(
                    kind="checked_reference_coordinate",
                    card=card["knowledge_item_id"],
                    anchor=b,
                    old_text=b["text"],
                    new_text=text,
                    new_question="Which reference point agrees with the coordinate offsets?",
                    units=units,
                    picture_units=photos[:1] or [base],
                    require_picture=True,
                    spans=[
                        dict(
                            start_ms=repeat["start_ms"],
                            end_ms=repeat["end_ms"],
                            role="repeated coordinate",
                        )
                    ],
                )
            )
    return result


def assignments(text):
    if re.search(
        (
            r"\d[.]\d|[%$/^]|\b(?:point \d|squared|cubed|percent|divided by|whether|never|"
            r"instead|not equal)\b"
        ),
        text,
        re.I,
    ):
        return []
    s = norm(text)
    return [
        (v, int(value.replace(" ", "")))
        for v, value in re.findall(
            r"\b(" + VAR + r")\s+(?:would have been|to be|be|=|was)\s+(" + INT + r")\b", s
        )
    ]


def map_events(rows, cards, voices, eqs):
    found = []
    for i, u in enumerate(rows):
        split = re.split(
            (
                r"\b(?:under (?:those|these) conditions|in that case|the outputs? (?:are|"
                r"is)|maps? (?:to|into)|gives the output)\b"
            ),
            u["text"],
            maxsplit=1,
            flags=re.I,
        )
        if len(split) != 2 or not (card := locate(cards, u)):
            continue
        inputs = assignments(split[0])
        outputs = assignments(split[1])
        if not 2 <= len(inputs) == len(outputs) <= 5 or len(dict(inputs + outputs)) != len(
            inputs
        ) + len(outputs):
            continue
        keys, old = zip(*inputs, strict=False)
        outdict = dict(outputs)
        prior = [
            (k, q) for k, q in enumerate(rows[:i]) if 0 <= u["start_ms"] - q["end_ms"] <= 15000
        ]
        nearby = [
            (k, q, name, x)
            for k, q in prior
            for name, x in assignments(q["text"])
            if name in keys and dict(inputs)[name] != x
        ]
        if len(nearby) != 1:
            continue
        _, clue, var, corr = nearby[0]
        proposed = tuple(corr if n == var else x for n, x in inputs)
        if not all((var, corr) in assignments(sound(clue, v)) for v in voices):
            continue
        local = rows[i : i + 35]
        repeat = [
            q
            for q in local
            if u["end_ms"] < q["start_ms"] <= u["end_ms"] + 65000
            and (m := TUPLE.search(q["text"]))
            and numbers(m[1]) == proposed
        ]
        confirmed_out = [
            q
            for q in local
            if u["end_ms"] < q["start_ms"] <= u["end_ms"] + 90000
            and dict(assignments(q["text"])) == outdict
            and all(dict(assignments(sound(q, v))) == outdict for v in voices)
        ]
        if len(repeat) != 1 or not confirmed_out:
            continue
        rep, after = repeat[0], confirmed_out[0]
        if not all(numeric_sound(v, rep, proposed) for v in voices) or not flow(
            [q for q in rows if clue["start_ms"] <= q["start_ms"] <= after["start_ms"]]
        ):
            continue
        # Either the full forward system checks every output, or a restated inverse
        # row determines one disputed component. Never infer a complete map from one row.
        checked = []
        inverse = []
        bad = False
        iv = dict(zip(keys, proposed, strict=False))
        old_iv = dict(inputs)
        for j in range(i - 1, -1, -1):
            if u["start_ms"] - rows[j]["end_ms"] > 900000:
                break
            if any(
                SHIFT.search(z["text"])
                or (
                    re.search(
                        (
                            r"\b(?:different|another|new) (?:object|matrix|example|system|"
                            r"problem|model)\b"
                        ),
                        z["text"],
                        re.I,
                    )
                )
                for z in rows[j:i]
            ):
                break
            for left, r in eqs[j]:
                for side, rhs in ((left, r), (r, left)):
                    tgt = singleton(rhs)
                    f = dict(side)
                    if tgt in outdict and set(f) == set(keys):
                        if sum(f[k] * iv[k] for k in f) != outdict[tgt]:
                            bad = True
                        else:
                            checked.append((tgt, j, side, rhs))
                    elif tgt == var and set(f) == set(outdict):
                        val = sum(f[k] * outdict[k] for k in f)
                        if val != corr:
                            bad = True
                        else:
                            inverse.append((j, side, rhs))
        if bad:
            continue
        if {x[0] for x in checked} == set(outdict) and any(
            sum(dict(side)[k] * old_iv[k] for k in keys) != outdict[t]
            for t, j, side, rhs in checked
        ):
            used = {q[0]: q for q in reversed(checked)}
            refs = [rows[q[1]] for q in used.values()]
            text = (
                f"The input {tuple_text(proposed)} maps to "
                f"{tuple_text(tuple(outdict.values()))}. Substitution into the stated "
                f"equations confirms these outputs; the earlier {fmt_var(var)} = "
                f"{old_iv[var]} does not."
            )
        elif inverse and len({(s, r) for j, s, r in inverse}) == 1:
            ref, side, rhs = inverse[0]
            refs = [rows[ref]]
            text = (
                f"With output {tuple_text(tuple(outdict.values()))}, {show(rhs)} = "
                f"{show(side)} gives {corr}, matching input {tuple_text(proposed)}. The "
                f"earlier {fmt_var(var)} = {old_iv[var]} conflicts."
            )
        else:
            continue
        found.append(
            dict(
                kind="checked_input_output_coordinate",
                card=card["knowledge_item_id"],
                anchor=u,
                old_text=u["text"],
                new_text=text,
                new_question="Which input component agrees?",
                units=[*refs, clue, u, rep, after],
                picture_units=[after, rep, u],
                require_picture=True,
                spans=[dict(start_ms=rep["start_ms"], end_ms=rep["end_ms"], role="repeated input")],
            )
        )
    return found
