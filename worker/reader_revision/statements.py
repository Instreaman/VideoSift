"""Format corrections and emit only the qualified alternatives."""

from . import compare, named_symbol


def statement(ev, line):
    def quote(u):
        return "“" + u["text"].strip(" .") + ".”"

    if ev["kind"] == "spoken_label_dispute":
        token = ev["label"]
        shown = line.replace(token, "[coordinate pair unresolved]")
        if ev["full_replacement"]:
            return (
                shown
                + "\nThe published caption labels this "
                + token
                + ". Two decodes of the same recording give the pair "
                + ev["full_replacement"]
                + ". Check the original diagram."
            )
        return (
            shown
            + "\nThe published caption labels this "
            + token
            + (
                ". The original audio does not reliably establish "
                "that pair. Use the original diagram to check "
                "the section."
            )
        )
    text = (
        "Previous statement (qualified immediately afterwards): "
        + line
        + "\nThe speaker qualifies the statement: "
        + quote(ev["correction"])
    )
    if ev.get("variation"):
        text += " " + quote(ev["variation"])
    if ev.get("condition"):
        text += " The stated condition is " + quote(ev["condition"])
    if ev.get("alternative"):
        text += " The notation is distinguished explicitly: " + quote(ev["alternative"])
    if ev.get("point"):
        text += " The reference point is given here: " + quote(ev["point"])
    if (
        ev.get("order")
        and ev.get("substitution")
        and ev.get("point")
        and ev.get("condition")
        and ev.get("variation")
    ):
        text += (
            " With the coefficients evaluated at that reference "
            "point and held fixed, the substitute estimates "
            "the change locally, for small displacements "
            "from the point. This is a first-order approximation. "
            "It need not give the exact change for an arbitrary "
            "displacement."
        )
    return text


def variants(event):
    yield event
    if event["kind"] != "spoken_qualification":
        return
    previous = len(event["units"])
    for keep in (("anchor", "correction", "condition", "variation"), ("anchor", "correction")):
        retained = [event[k] for k in keep if event.get(k)]
        if len(retained) >= previous:
            continue
        smaller = dict(event, units=retained)
        for name in (
            "condition",
            "variation",
            "alternative",
            "point",
            "substitution",
            "rate",
            "order",
        ):
            if name not in keep:
                smaller[name] = None
        yield smaller
        previous = len(retained)


def body_events(units, cues, voices, notes, cards):
    cases = compare.candidates(units, cues, voices, notes)
    for e in cases:
        e["units"] = []
        for u in [e["fact"], e["peer"], e["vertical"], e["enumeration"], *e["related"]]:
            if u not in e["units"]:
                e["units"].append(u)
    changes = named_symbol.events(units, cards, voices)
    for e in changes:
        old = next(c for c in cards if c["knowledge_item_id"] == e["card"])
        if not compare.ownership(e["anchor"], old["_sources"]):
            continue
        if all(
            u["start_ms"] <= p["start_ms"] < p["end_ms"] <= u["end_ms"]
            for u, p in zip(e["units"], e["spoken_letters"], strict=False)
        ):
            yield e
    yield from cases


def comparison(e):
    if e["kind"] == "named_symbol_correction":
        return e["new_text"]
    if e["mode"] == "spoken_value":
        return e["fact"]["text"]
    return (
        e["case"]
        + " — "
        + e["property"]
        + ". The original board below shows the expression used for this case."
    )
