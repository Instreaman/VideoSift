"""Use source-stated vector length and unit scale, or an explicit measured-unit equivalence."""

import re

from .numeric_revisions import norm
from .scope import BREAK

NORM = re.compile(
    r"\b(?:the |its )?(?:magnitude|norm|length)\s+of\s+(?P<value>[a-z0-9_ "
    r"-]{2,60}?)\s+(?:is|was|equals?|becomes?)\b",
    re.I,
)
REMOVE = re.compile(
    r"\b(?:the )?(?P<name>[a-z]\w*)\s+(?:vector|"
    r"direction|axis|basis)\s+(?:drops? out|cancels?|"
    r"disappears?|can be omitted|does not contribute)",
    re.I,
)
ONE = re.compile(r"\b(?:magnitude|length|norm)\s+(?:is|equals?|of)\s*(?:1|one)\b", re.I)
TIMES = re.compile(
    r"\b(?:times|multiplied by)\s+(?:the |a )?(?:unit )?(?:vector|direction|axis|basis)\s+([\w-]+)",
    re.I,
)
UNIT = re.compile(
    r"\b(?:unit (?:vector|direction|axis|basis)|"
    r"(?:vector|axis|direction) of (?:unit|length "
    r"(?:one|1)))\b",
    re.I,
)
TYPE = re.compile(
    r"\b(?:the |its |our )(?P<name>[a-z][\w-]*(?: "
    r"[a-z][\w-]*){0,2}?)\s+of\s+.{1,54}?\b(?:is|"
    r"equals?|was)\s+(?:(?:exactly|just|precisely|"
    r"simply|equal to)\s+)*(?:the )?(?:magnitude|"
    r"norm|length)\s+of\s+",
    re.I,
)
PRODUCT = re.compile(
    r"(?P<subject>[\w -]+?)\s+(?P<eq>(?:is\s+(?:(?:approximately|"
    r"exactly|precisely|roughly)\s+)?(?:equal\s+to\s+)?|"
    r"equals?\s+))(?P<coeff>[^,;=]{2,110}?)\s+(?:times|"
    r"multiplied by)\s+(?P<scale>[^,;.!?]{1,55})[.!]?$",
    re.I,
)
NAMING = re.compile(
    r"\b(?:is|was|equals?|denotes?|called|represents?)\s+(?:(?:approximately|exactly|precisely|just|simply|the|a|an)\s+)*([a-z][a-z-]+)",
    re.I,
)
ORIENT = re.compile(
    r"\b(?:signed|oriented|keep (?:its |the )?sign|"
    r"opposite signs?|not (?:a |the |its )?(?:length|"
    r"magnitude|norm)|(?:directional|oriented) component|"
    r"sign matters|not necessarily positive|allowed "
    r"to be negative)\b",
    re.I,
)
STOP = set(
    (
        "a an and are at by can data defined equation "
        "expression for from given has here in into "
        "is it its my of old on or our part precisely "
        "quantity result scalar simply that the their "
        "then these this those to value was we what "
        "which with words you your is another exactly "
        "approximately either again so general these "
        "represents called"
    ).split()
)
WRAP = re.compile(
    r"\b(?:final|end result|therefore|putting|hence|"
    r"consequently|in other words|equivalent|same "
    r"as|collect|obtain|resulting)\b",
    re.I,
)


def plain(t):
    return " " + " ".join(norm(t)) + " "


def spoken_label(t):
    return re.sub(r"(?<=[A-Za-z])_([A-Za-z])\b", r" sub \1", t)


def terms(t):
    return [w for w in norm(t) if re.fullmatch(r"[a-z]{2,}", w) and w not in STOP]


def show(u, cards):
    matches = []
    for c in cards:
        if not any(
            r["start_ms"] <= u["start_ms"] < u["end_ms"] <= r["end_ms"] and u["text"] in r["quote"]
            for r in c["_sources"]
        ):
            continue
        for line in c["text"].splitlines():
            a, b = plain(line), plain(u["text"])
            if (a == b or a in b and len(a) > 0.74 * len(b)) and c["text"].splitlines().count(
                line
            ) == 1:
                matches.append((c, line))
    return matches


def samples(u, v):
    return " ".join(q[0] for q in v.ws if u["start_ms"] - 260 <= q[1] < u["end_ms"] + 260)


def speech_has(u, term, voices):
    return all(plain(term) in plain(samples(u, v)) for v in voices)


def among(u, v, rows):
    return [x for x in rows if u["end_ms"] <= x["start_ms"] < v["start_ms"]]


def later_source(row, u, rows, limit):
    return 0 <= u["start_ms"] - row["end_ms"] <= limit and not any(
        BREAK.search(v["text"]) or ORIENT.search(v["text"]) for v in among(row, u, rows)
    )


def speak_unit(u, name, voices):
    return all(
        plain("vector " + name) in plain(samples(u, v))
        or plain("direction " + name) in plain(samples(u, v))
        or plain("axis " + name) in plain(samples(u, v))
        or plain("basis " + name) in plain(samples(u, v))
        for v in voices
    )


def complete_identity(f, n, value, voices):
    # A differently segmented or shortened spoken name is accepted only if the same study-specific
    # expression recurs on that individual decoding, with a separately authenticated written label.
    for i, voice in enumerate(voices):
        q = NORM.search(samples(n, voice))
        if not q:
            return False
        heard = q["value"].strip()
        if (
            plain(heard) not in plain(samples(f, voice))
            or not terms(heard)
            and len(norm(heard)) < 1
        ):
            return False
        if i == 0 and plain(heard) != plain(value):
            return False
    return True


def short_subject(s):
    return re.split(
        r"\b(?:in other words|therefore|hence|then|namely|we obtain|we get|that means)\b",
        s,
        flags=re.I,
    )[-1].strip(" ,")


def magnitude(units, cards, voices):
    results = []
    for rank, n in enumerate(units):
        t = n["text"]
        m = NORM.search(t)
        out = REMOVE.search(t)
        if not (m and out and ONE.search(t)) or ORIENT.search(t):
            continue
        name = out["name"]
        subject = m["value"].strip()
        if not all(
            ONE.search(samples(n, v))
            and (r := REMOVE.search(samples(n, v)))
            and r["name"].lower() == name.lower()
            for v in voices
        ):
            continue
        past = [u for u in units[:rank] if 0 <= n["start_ms"] - u["end_ms"] <= 165000]
        original = None
        for u in reversed(past):
            phrase = u["text"]
            if (
                (f := TIMES.search(phrase))
                and f[1].lower() == name.lower()
                and UNIT.search(phrase)
                and plain(subject) in plain(phrase[: f.start()])
                and speak_unit(u, name, voices)
                and complete_identity(u, n, subject, voices)
            ):
                if not any(BREAK.search(x["text"]) for x in among(u, n, units)):
                    original = u
                    break
        if not original:
            continue
        measure = None
        for u in reversed(units[:rank]):
            if n["start_ms"] - u["end_ms"] > 280000:
                break
            typ = TYPE.search(u["text"])
            if not typ or not speech_has(u, typ["name"], voices):
                continue
            label_tokens = {q for q in norm(subject) if len(q) >= 2}
            if len(label_tokens & set(norm(u["text"]))) < min(2, len(label_tokens)):
                continue
            measure = (u, typ["name"].lower())
            break
        if not measure:
            continue
        for pos, d in enumerate(units[rank + 1 : rank + 12], rank + 1):
            if not later_source(n, d, units, 65000):
                continue
            line = PRODUCT.search(d["text"].split(",")[-1].strip())
            owner = show(d, cards)
            if not line or not owner or ORIENT.search(d["text"]) or "absolute" in d["text"].lower():
                continue
            coeff = line["coeff"].strip()
            scale = line["scale"].strip()
            property_names = terms(coeff)
            if not property_names or not speech_has(
                d, " ".join(coeff.split()[: min(6, len(coeff.split()))]), voices
            ):
                continue
            identifier = next(
                (
                    u
                    for u in reversed(among(n, d, units))
                    if any(m[1].lower() == property_names[0] for m in NAMING.finditer(u["text"]))
                    and property_names[0] in terms(u["text"])
                    and speech_has(u, property_names[0], voices)
                ),
                None,
            )
            if not identifier:
                continue
            measured = short_subject(line["subject"])
            if not measured or any(word in measured.lower().split() for word in ("not", "never")):
                continue
            # |c*s| equals |c|*s only for an unsigned reference scale. Establish that the
            # instructor identified the other factor as an element of the same measured size.
            typed_scale = measure[1] + " " + spoken_label(scale)
            scale_proof = next(
                (
                    u
                    for u in reversed(units[:pos])
                    if plain(typed_scale) in plain(u["text"])
                    and not ORIENT.search(u["text"])
                    and speech_has(u, typed_scale, voices)
                ),
                None,
            )
            if not scale_proof:
                continue
            target_type = None
            if measure[1] not in terms(measured):
                pattern = re.compile(
                    r"\b"
                    + re.escape(spoken_label(measured))
                    + (
                        r"\s+(?:is|equals?|was)\s+(?:(?:only|approximately|"
                        r"exactly|equal|to|the|an?)\s+){0,6}"
                    )
                    + re.escape(measure[1])
                    + r"\b",
                    re.I,
                )
                target_type = next(
                    (
                        u
                        for u in reversed(units[:pos])
                        if pattern.search(spoken_label(u["text"]))
                        and not ORIENT.search(u["text"])
                        and speech_has(u, measure[1], voices)
                    ),
                    None,
                )
                if not target_type:
                    continue
            o, oldline = owner[0]
            # The optional later state must share an explicit measured property or scalar factor.
            follow = [
                u
                for u in units[pos + 1 : pos + 14]
                if later_source(d, u, units, 75000)
                and (
                    plain(measure[1]) in plain(u["text"])
                    or plain(property_names[0]) in plain(u["text"])
                )
                and not (ORIENT.search(u["text"]) or u["text"].rstrip().endswith("?"))
            ]
            f = next((u for u in follow if plain(measure[1]) in plain(u["text"])), None)
            body = (
                measured
                + " "
                + line["eq"].strip()
                + " the absolute value of "
                + coeff
                + " times "
                + scale
                + ". "
                + (
                    "The unit direction has magnitude one. If the "
                    "coefficient is negative, using it with its "
                    "sign in the final "
                )
                + measure[1]
                + " calculation conflicts with the preceding magnitude."
            )
            evidence = (
                [original, measure[0], scale_proof]
                + ([target_type] if target_type else [])
                + [n, identifier, d]
                + ([f] if f else [])
            )
            results.append(
                dict(
                    kind="unit_direction_scalar_magnitude",
                    card=o["knowledge_item_id"],
                    anchor=d,
                    units=evidence,
                    old_text=oldline,
                    new_text=body,
                    preferred=[u for u in (f, d) if u],
                    require_mark=True,
                    scope_sources=[n, identifier, d],
                    pictures=[],
                )
            )
            break
    return results


LABEL = re.compile(
    r"\b(?P<subject>(?:(?:the|our|this|its|a) )?[a-z][a-z "
    r"-]{1,38}?)\s+(?:is|was|reads?|measures?|equals?)\s+(?P<n>[-+]?\d+(?:\.\d+)?|"
    r"(?:minus |negative )?[a-z]+)\s+(?P<unit>[a-z][a-z-]+)\s*[,;(]\s*(?:or|"
    r"equivalently|which is|that is|equivalent to)\s+(?P<m>[-+]?\d+(?:\.\d+)?|"
    r"(?:minus |negative )?[a-z]+)\s+(?P<alt>[a-z][a-z-]+)\b",
    re.I,
)


def conversions(units, cards, voices):
    out = []
    for u in units:
        t = u["text"]
        if (
            t.rstrip().endswith("?")
            or BREAK.search(t)
            or re.search(r"\b(?:maybe|might|assume|suppose|hypothetical|wrong|instead)\b", t, re.I)
        ):
            continue
        for m in LABEL.finditer(t):
            if (
                m["unit"] == m["alt"]
                or not any(w.isnumeric() for w in norm(m["n"]))
                or not any(w.isnumeric() for w in norm(m["m"]))
            ):
                continue
            if bool(set(norm(m["n"])) & {"minus", "negative"}) != bool(
                set(norm(m["m"])) & {"minus", "negative"}
            ):
                continue
            if not speech_has(u, m[0], voices):
                continue
            items = []
            for c in cards:
                if not any(
                    s["start_ms"] <= u["end_ms"] + 10000 and u["start_ms"] - 10000 <= s["end_ms"]
                    for s in c["_sources"]
                ):
                    continue
                if all(
                    plain(x) in plain(c["text"]) for x in (m["subject"], m["n"] + " " + m["unit"])
                ) and plain(m["m"] + " " + m["alt"]) not in plain(c["text"]):
                    items.append(c)
            if len(items) != 1 or any(plain(m[0]) in plain(c["text"]) for c in cards):
                continue
            out.append(
                dict(
                    kind="stated_unit_equivalence",
                    card=items[0]["knowledge_item_id"],
                    anchor=u,
                    units=[u],
                    new_text=t,
                    preferred=[u],
                    require_mark=False,
                    pictures=[],
                )
            )
    return out


def events(units, cards, voices):
    rows = sorted(units, key=lambda v: v["start_ms"])
    return magnitude(rows, cards, voices) + conversions(rows, cards, voices)
