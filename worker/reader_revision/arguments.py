"""Publish the chronological reasoning and correction stages using authenticated source spans."""

from hashlib import sha256

from . import (
    algebra,
    chain_sum,
    chains,
    extra_clauses,
    opposite_sign,
    proximity,
    scope,
    statements,
    terminal_claims,
)
from .numeric_admission import Window, register_parts
from .numeric_pool import ComparisonPool, Pool, compact
from .numeric_terminal import views
from .packet import mark_change
from .registration import Registration, Unbound
from .structure import features


def support(u, trial):
    return dict(
        evidence_id=trial.owner(u), text=u["text"], start_ms=u["start_ms"], end_ms=u["end_ms"]
    )


def shot(scenes, trial, u, padding=0, tail=None, structure=False):
    owner = next(r for r in trial.rows if r["evidence_id"] == trial.owner(u))
    if tail is not None:
        interval = (max(u["start_ms"], u["end_ms"] - tail), u["end_ms"])
    else:
        left, right = padding if isinstance(padding, tuple) else (padding, padding)
        interval = (u["start_ms"] - left, u["end_ms"] + right)
    view = scenes.choose(owner, u, interval, structure=structure)
    if not view:
        return None
    fig, _, clip = view
    f = dict(fig, evidence_id=owner["evidence_id"])
    if clip:
        f["clip"] = list(clip)
    return f


def reasoning(notes, reg, units, cues, alignment, scenes, forbidden):
    words, second = [v.ws for v in reg.voices]
    extra = extra_clauses.supplement(cues, alignment, units, words, second)
    source = sorted(
        (
            u
            for u in units + extra
            if not any(lo < u["end_ms"] and u["start_ms"] < hi for lo, hi in forbidden)
        ),
        key=lambda u: u["start_ms"],
    )
    bodies = [n["body"] for n in notes]
    events = sorted(
        algebra.symbolic(source) + chains.chains(source, bodies),
        key=lambda c: (-c["score"], -c["units"][0]["start_ms"]),
    )
    budget = reg.source(Pool, source, forbidden)
    result = []
    limit = min(3, max(1, (source[-1]["end_ms"] + 599999) // 600000)) if source else 0
    previous = set()
    for c in events:
        if len(result) >= limit:
            break
        if c["score"] < 15 or len(c["units"]) < 3:
            continue
        a, b = c["units"][0]["start_ms"], c["terminal"]["end_ms"]
        if any(a < y + 70000 and x - 70000 < b for x, y in result):
            continue
        if not c.get("body") and (
            len(c["units"]) < 4 or len(set(u["text"] for u in c["units"])) != len(c["units"])
        ):
            continue
        trial = budget.fork()
        chosen = []
        try:
            for u in c.get("required", c["units"]):
                if not trial.register(u):
                    break
                chosen.append(u)
            else:
                for u in c["units"]:
                    if u not in chosen:
                        t = trial.fork()
                        if t.register(u):
                            chosen.append(u)
                            trial = t
                chosen.sort(key=lambda u: u["start_ms"])
                if not c.get("body") and chains.in_one_card(chosen, bodies):
                    continue
                if c["kind"] == "observed_reasoning":
                    body = "\n".join(
                        k + " — " + u["text"]
                        for k, u in zip(
                            ("Condition", "Operation", "Observed result", "Inference"),
                            chosen,
                            strict=False,
                        )
                    )
                else:
                    body = c.get("body") or "\n".join(u["text"] for u in chosen)
                choices = []
                for u in [c["intermediate"], c["operation"], *reversed(chosen)]:
                    if u in chosen and u not in choices:
                        choices.append(u)
                figure = None
                for u in choices[:4]:
                    fig = shot(scenes, trial, u, (5200, 4500), structure=True)
                    if fig and fig.get("clip") and fig["frame_sha256"] not in previous:
                        figure = fig
                        break
                if not figure:
                    continue
                ctx = [support(u, trial) for u in chosen]
                card = dict(
                    knowledge_item_id="reason_"
                    + sha256(compact([(u["start_ms"], u["end_ms"]) for u in chosen])).hexdigest()[
                        :16
                    ],
                    kind=c["kind"],
                    body=body,
                    question="What are the steps in this argument?",
                    start_ms=a,
                    end_ms=b,
                    support=ctx,
                    figures=[figure],
                    evidence_ids=list(dict.fromkeys(u["evidence_id"] for u in ctx)),
                )
                mark_change(card, c["kind"], body, ctx, [figure])
                card["revisions"][-1]["stage"] = 7
                if reg.apply(trial, notes, chosen, lambda ns, card=card: ns.append(card)):
                    result.append((a, b))
                    previous.add(figure["frame_sha256"])
                    budget = trial
        except Unbound:
            continue


def figures(stage, e, trial, scenes, terminal, previous):
    def gather(options, **kwargs):
        for u in options:
            if u and any(
                r["start_ms"] <= u["start_ms"] < u["end_ms"] <= r["end_ms"]
                and u["text"] in r["quote"]
                for r in trial.rows
            ):
                f = shot(scenes, trial, u, **kwargs)
                if f:
                    return f
        return None

    pictures = []
    if stage == 8:
        f = gather(
            [e.get(k) for k in ("condition", "variation", "anchor", "alternative")], padding=900
        )
        if f:
            pictures.append(f)
    elif stage == 9 and e.get("mode") == "original_board":
        for u, span, min_rows in [(e["fact"], 450, 1)] + [(v, 1100, 2) for v in e["related"][:1]]:
            f = gather([u], tail=span)
            if f:
                img = next(scenes.images([(f["pts_ms"], f["end_ms"])]))[2]
                if features(img)["relation_like_rows"] >= min_rows and (
                    not pictures
                    or abs(f["pts_ms"] - pictures[0]["pts_ms"]) >= 1500
                    and f["frame_sha256"] != pictures[0]["frame_sha256"]
                ):
                    pictures.append(f)
                    continue
            if min_rows == 1:
                return []
    elif stage == 10:
        f = gather(e.get("picture_units", []))
        if f:
            pictures.append(f)
    elif stage == 11:
        pictures = views(terminal, Window(trial.rows), e, previous)
    return pictures


def modify(notes, stage, e, ctx, pictures):
    for key in e.get("cards", [e["card"]]):
        n = next(n for n in notes if n["knowledge_item_id"] == key)
        old = e.get("old_text")
        if stage == 8:
            wanted = scope.plain(e["anchor"]["text"])
            matches = [
                s
                for s in n["body"].splitlines()
                if s
                and (
                    scope.plain(s) == wanted
                    or scope.plain(s) in wanted
                    and len(scope.plain(s)) >= 0.76 * len(wanted)
                    or wanted in scope.plain(s)
                    and len(wanted) >= 0.76 * len(scope.plain(s))
                )
            ]
            if len(matches) != 1:
                raise Unbound
            old = matches[0]
            body = statements.statement(e, old)
        elif stage == 9:
            body = statements.comparison(e)
        else:
            body = e["new_text"]
        if old:
            if n["body"].splitlines().count(old) != 1:
                raise Unbound
            n["body"] = n["body"].replace(old, body, 1)
        else:
            n["body"] += "\n" + body
        if stage == 8 and e["kind"] == "spoken_label_dispute":
            n["question"] = n["question"].replace(e["label"], "the indicated section")
        if old and e.get("new_question"):
            n["question"] = n["question"].replace(old, e["new_question"])
        n["support"].extend(dict(v) for v in ctx if v not in n["support"])
        n["evidence_ids"] = list(dict.fromkeys(n["evidence_ids"] + [q["evidence_id"] for q in ctx]))
        n["figures"].extend(dict(v) for v in pictures)
        mark_change(
            n,
            e["kind"],
            body,
            ctx,
            pictures,
            spans=e.get("spans", []),
            question=e.get("new_question"),
        )
        n["revisions"][-1]["stage"] = stage
        if notice := e.get("caption_notice"):
            for card in notes:
                for f in card["figures"]:
                    if notice["start_ms"] <= f["pts_ms"] <= notice["end_ms"]:
                        f["notice"] = notice["text"]


def corrections(stage, notes, reg, units, cues, scenes, terminal, blocked):
    source = [
        u for u in units if not any(lo < u["end_ms"] and u["start_ms"] < hi for lo, hi in blocked)
    ]
    cards = [
        dict(
            knowledge_item_id=n["knowledge_item_id"],
            text=n["body"],
            evidence_ids=[reg.pool.resolve(k) for k in n["evidence_ids"]],
            _sources=[reg.pool.rows[reg.pool.resolve(k)] for k in n["evidence_ids"]],
        )
        for n in notes
    ]
    voices = reg.voices
    if stage == 8:
        source = sorted(
            source + scope.recover(cues, *voices), key=lambda u: (u["start_ms"], u["end_ms"])
        )
        offers = scope.events(source, cards, voices)
    elif stage == 9:
        orig = dict(citations=list(reg.pool.rows.values()), summary=dict(items=cards))
        offers = list(statements.body_events(source, cues, voices, orig, cards))
    elif stage == 10:
        offers = opposite_sign.events(source, cards, voices) + proximity.select(
            source, cues, voices, cards
        )
    else:
        offers = chain_sum.events(source, cards, voices) + terminal_claims.events(
            source, cards, voices
        )
    offers = [
        e
        for e in offers
        if all(
            not any(lo < u["end_ms"] and u["start_ms"] < hi for lo, hi in blocked)
            for u in e["units"]
        )
    ]
    allunits = sorted(source + [u for e in offers for u in e["units"]], key=lambda u: u["start_ms"])
    worker = reg.source(Pool if stage == 8 else ComparisonPool, allunits, blocked)
    accepted = []
    owned = set()
    protected = []
    for offer in offers:
        keys = set(offer.get("cards", [offer["card"]]))
        if keys & owned or len(accepted) >= (3 if stage == 9 else 4):
            continue
        for e in statements.variants(offer) if stage == 8 else [offer]:
            trial = worker.fork()
            registered = []
            try:
                for u in e["units"]:
                    pieces = register_parts(u, trial.rows, voices[0]) if stage >= 10 else [u]
                    if not pieces or not all(trial.register(p) for p in pieces):
                        break
                    registered.extend(p for p in pieces if p not in registered)
                else:
                    pics = figures(
                        stage,
                        e,
                        trial,
                        scenes,
                        terminal,
                        [f["pts_ms"] for n in notes for f in n["figures"]],
                    )
                    required = (
                        e.get("require_mark")
                        or e.get("require_picture")
                        or e.get("mode") == "original_board"
                        or e["kind"] == "spoken_label_dispute"
                    )
                    if required and not pics:
                        continue
                    ctx = [support(u, trial) for u in registered]
                    choices = [pics]
                    if len(pics) > 1:
                        choices.append(pics[:1])
                    if pics and stage == 8 and not required:
                        choices.append([])
                    for group in choices:
                        if reg.apply(
                            trial,
                            notes,
                            registered,
                            lambda ns, e=e, ctx=ctx, g=group: modify(ns, stage, e, ctx, g),
                        ):
                            accepted.append(e)
                            owned.update(keys)
                            protected.extend((u["start_ms"], u["end_ms"]) for u in registered)
                            worker = trial
                            break
                    if keys & owned:
                        break
            except Unbound:
                continue
    return protected


def revise(notes, pool, units, obs, cues, scenes, terminal, protected, fits):
    accepted = [u for u in units if u.get("proof")]
    reg = Registration(pool, units, cues, obs["words"], obs["alternate_words"], fits)
    count = len(notes)
    reasoning(notes, reg, accepted, cues, obs["alignment"], scenes, protected)
    if len(notes) > count:
        fits.checkpoint(7)
    for stage in range(8, 12):
        more = corrections(stage, notes, reg, accepted, cues, scenes, terminal, protected)
        if more:
            protected.extend(more)
            fits.checkpoint(stage)
