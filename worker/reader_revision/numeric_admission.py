"""Admit a correction only when every spoken excerpt and required picture is bound."""

from copy import deepcopy

from .numeric_excerpt import bind_excerpt, retimed_definition
from .numeric_pool import ScopePool, SourcePool, eid, inside
from .numeric_revisions import Audio, norm, proposals
from .numeric_terminal import views
from .packet import mark_change


def register_parts(u, rows, voice):
    if any(inside(u, r) for r in rows):
        return [u]
    overlap = [r for r in rows if r["start_ms"] < u["end_ms"] and u["start_ms"] < r["end_ms"]]
    if not overlap:
        return [u]
    if not (
        u.get("proof", "").startswith(("complete_phrase_in_two", "ordered_recording_clause"))
        and u.get("word_last") is not None
    ):
        return []
    a, b = u["word_first"], u["word_last"]
    words = voice.ws[a : b + 1]
    if norm(" ".join(z[0] for z in words)) != norm(u["text"]):
        return []
    segments = []
    for j, w in enumerate(words, a):
        active = [r for r in overlap if r["start_ms"] < w[2] and w[1] < r["end_ms"]]
        if (
            len(active) > 1
            or active
            and not active[0]["start_ms"] <= w[1] < w[2] <= active[0]["end_ms"]
        ):
            return []
        tag = active[0]["evidence_id"] if active else None
        if not segments or segments[-1][0] != tag:
            segments.append([tag, j, j])
        else:
            segments[-1][2] = j
    result = []
    for tag, left, h in segments:
        sub = dict(
            u,
            text=" ".join(v[0] for v in voice.ws[left : h + 1]),
            start_ms=voice.ws[left][1],
            end_ms=voice.ws[h][2],
            word_first=left,
            word_last=h,
            original_verified_extent=[u["start_ms"], u["end_ms"]],
        )
        if tag and not any(inside(sub, r) for r in overlap):
            return []
        result.append(sub)
    return result


class Window:
    def __init__(self, rows):
        self.items = rows
        self.rows = {r["evidence_id"]: r for r in rows}

    def contained(self, start, end):
        ids = [
            r["evidence_id"]
            for r in self.items
            if r["kind"] == "speech" and r["start_ms"] <= start < end <= r["end_ms"]
        ]
        return ids[0] if len(ids) == 1 else None


def apply_numeric(rows, pool, units, words, alternate, cues, terminal, *, protected_units, fits):
    """Apply the frozen two-pass selector; an unavailable source frame suspends the job."""
    forbidden = list(protected_units)
    initial_units = {(u["start_ms"], u["end_ms"], u["text"]): i for i, u in enumerate(units)}
    raw_ids = set(pool.native_speech_ids)
    voices = Audio(words), Audio(alternate)
    pool.numeric_leaves = getattr(pool, "numeric_leaves", {})
    pool.numeric_joins = getattr(pool, "numeric_joins", [])
    for stage, maximum, cls in [(12, 4, ScopePool), (13, 5, SourcePool)]:
        selected = set()
        offers = proposals(stage, rows, pool, units, words, alternate, cues, forbidden)
        if not offers:
            continue
        source = [
            u
            for u in units
            if u.get("proof")
            and not any(lo < u["end_ms"] and u["start_ms"] < hi for lo, hi in forbidden)
        ]
        source.extend(u for offer in offers for u in offer["units"])
        stage_rows = [
            {
                k: v
                for k, v in r.items()
                if k in ("kind", "quote", "start_ms", "end_ms", "evidence_id")
            }
            for r in pool.rows.values()
        ]
        worker = cls(
            stage_rows,
            sorted(source, key=lambda u: u["start_ms"]),
            words,
            alternate,
            allow_expansion=not forbidden
            and all("withheld" not in r["quote"].lower() for r in stage_rows),
        )
        worker.native_ids = raw_ids
        previous_pts = [f["pts_ms"] for card in rows for f in card["figures"]]

        def provenance(u):
            key = (u["start_ms"], u["end_ms"], u["text"])
            if key in initial_units:
                return [dict(kind="unit", index=initial_units[key])]
            if (
                u.get("proof")
                == "full_definition_in_original_audio_plus_decisive_operand_count_in_both_decodes"
            ):
                original = (*u["original_verified_extent"], u["text"])
                index = initial_units[original]
                return [retimed_definition(index, u, voices)]
            if u.get("original_verified_extent"):
                a, b = u["word_first"], u["word_last"]
                if (u["start_ms"], u["end_ms"], u["text"]) != (
                    words[a][1],
                    words[b][2],
                    " ".join(w[0] for w in words[a : b + 1]),
                ):
                    raise ValueError("Split speech no longer matches original clock")
                return [dict(kind="words", first=a, last=b)]
            part = bind_excerpt(u, cues, voices)
            if part is None:
                raise ValueError("A numeric excerpt has no dual-clock subtitle proof")
            return [part]

        worker.parts = provenance
        accepted_units = []
        for offer in offers:
            if len(selected) >= maximum or offer["card"] in selected:
                continue
            card = next(r for r in rows if r["knowledge_item_id"] == offer["card"])
            old = offer["old_text"]
            if card["body"].splitlines().count(old) != 1:
                continue
            trial = worker.fork()
            registered = []
            succeeded = True
            for u in offer["units"]:
                parts = register_parts(u, trial.rows, voices[0])
                if not parts or not all(trial.register(part) for part in parts):
                    succeeded = False
                    break
                registered.extend(part for part in parts if part not in registered)
            if not succeeded:
                continue
            if any(
                not any(
                    u["start_ms"] <= v["start_ms"] < v["end_ms"] <= u["end_ms"]
                    for u in offer["units"]
                )
                for v in offer.get("spans", [])
            ):
                raise ValueError("Numeric statement outside the confirmed source")
            figures = views(terminal, Window(trial.rows), offer, previous_pts)
            if (offer.get("require_picture") or offer.get("require_mark")) and not figures:
                continue
            oldrows, oldaliases = pool.rows, pool.alias.copy()
            original = deepcopy(card)
            pool.rows = {
                r["evidence_id"]: {k: v for k, v in r.items() if k != "previous"}
                for r in trial.rows
            }
            mapping = trial.mapping()
            # The prior stage and each intermediate accepted proposal can have distinct IDs.
            # Every earlier alias must lead to exactly one new containing, literal source.
            for k in oldrows:
                if k in pool.rows:
                    continue
                owning = [
                    r["evidence_id"]
                    for r in pool.rows.values()
                    if r["start_ms"] <= oldrows[k]["start_ms"]
                    and oldrows[k]["end_ms"] <= r["end_ms"]
                    and oldrows[k]["quote"] in r["quote"]
                ]
                if len(owning) != 1 or k in mapping and mapping[k] != owning[0]:
                    raise ValueError("Numeric revision dropped an older quotation")
                pool.alias[k] = owning[0]
            for k in pool.rows:
                pool.alias[k] = k
            support = [
                dict(
                    evidence_id=trial.owner(u),
                    start_ms=u["start_ms"],
                    end_ms=u["end_ms"],
                    text=u["text"],
                )
                for u in registered
            ]
            card["body"] = card["body"].replace(old, offer["new_text"], 1)
            if offer.get("new_question") and old in card["question"]:
                card["question"] = card["question"].replace(old, offer["new_question"])
                card["published_question"] = offer["new_question"]
            card["support"] = list(card["support"]) + [
                s for s in support if s not in card["support"]
            ]
            card["evidence_ids"] = list(
                dict.fromkeys(card["evidence_ids"] + [s["evidence_id"] for s in support])
            )
            card["figures"] = list(card["figures"]) + figures
            mark_change(
                card,
                offer["kind"],
                offer["new_text"],
                support,
                figures,
                spans=offer.get("spans", []),
                question=offer.get("new_question"),
            )
            card["revisions"][-1]["stage"] = stage
            if not fits():
                pool.rows = oldrows
                pool.alias = oldaliases
                card.clear()
                card.update(original)
                continue

            def publish(key, oldrows=oldrows, trial=trial, registered=registered):
                if (
                    key in oldrows
                    or key in pool.numeric_leaves
                    or any(j["result"] == key for j in pool.numeric_joins)
                ):
                    return
                if key in trial.proofs:
                    node = trial.proofs[key]
                    publish(node["left"])
                    publish(node["right"])
                    pool.numeric_joins.append(node)
                    return
                matches = [
                    u for u in registered if eid(u["start_ms"], u["end_ms"], u["text"]) == key
                ]
                if not matches:
                    raise ValueError("Unknown numeric speech evidence")
                u = matches[0]
                p = provenance(u)
                first = u.get("word_first", p[0].get("first_word"))
                last = u.get("word_last", p[0].get("last_word"))
                pool.numeric_leaves[key] = (first, last, p)

            for key in pool.rows:
                publish(key)
            for n in rows:
                n["evidence_ids"] = list(dict.fromkeys(pool.resolve(k) for k in n["evidence_ids"]))
                for q in n["support"] + n["figures"]:
                    q["evidence_id"] = pool.resolve(q["evidence_id"])
            worker = trial
            selected.add(offer["card"])
            accepted_units.extend(registered)
        forbidden.extend((u["start_ms"], u["end_ms"]) for u in accepted_units)
        if selected and hasattr(fits, "checkpoint"):
            fits.checkpoint(stage)
