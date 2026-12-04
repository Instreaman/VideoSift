"""Admit revisions only when the authenticated speech pool can bind each source atom."""

from copy import deepcopy

from .numeric_excerpt import bind_excerpt, compact_index_proof
from .numeric_pool import eid
from .scope import Audio


class Registration:
    def __init__(self, pool, units, cues, first, alternate, fits):
        self.pool = pool
        self.cues = cues
        self.words = first
        self.voices = Audio(first), Audio(alternate)
        self.fits = fits
        self.units = {(u["start_ms"], u["end_ms"], u["text"]): i for i, u in enumerate(units)}
        pool.numeric_leaves = {}
        pool.numeric_joins = []

    def parts(self, u):
        key = (u["start_ms"], u["end_ms"], u["text"])
        if key in self.units:
            return [dict(kind="unit", index=self.units[key])]
        first, last = u.get("word_first"), u.get("word_last")
        if first is not None and last is not None and 0 <= first <= last < len(self.words):
            chunk = self.words[first : last + 1]
            if (
                " ".join(w[0] for w in chunk) == u["text"]
                and (chunk[0][1], chunk[-1][2]) == key[:2]
            ):
                return [dict(kind="words", first=first, last=last)]
        part = (
            compact_index_proof(u, self.cues, self.voices)
            if u.get("author_notation")
            else bind_excerpt(u, self.cues, self.voices)
        )
        if part is None:
            raise Unbound
        return [part]

    def source(self, cls, units, blocked):
        p = self.pool
        worker = cls(
            list(p.rows.values()),
            units,
            *[v.ws for v in self.voices],
            allow_expansion=not blocked
            and all("withheld" not in v["quote"].lower() for v in p.rows.values()),
        )
        worker.parts = self.parts
        return worker

    def apply(self, trial, notes, registered, change):
        p = self.pool
        oldrows = p.rows
        oldalias = dict(p.alias)
        mapping = trial.mapping()
        proposed = deepcopy(notes)
        change(proposed)
        p.alias = {k: mapping.get(p.resolve(k), p.resolve(k)) for k in oldalias}
        p.rows = {
            r["evidence_id"]: {k: v for k, v in r.items() if k != "previous"} for r in trial.rows
        }
        p.alias.update({k: k for k in p.rows})
        for n in proposed:
            n["evidence_ids"] = list(dict.fromkeys(p.resolve(k) for k in n["evidence_ids"]))
            for item in n["support"] + n["figures"]:
                item["evidence_id"] = p.resolve(item["evidence_id"])
        old = notes[:]
        notes[:] = proposed
        if not self.fits():
            notes[:] = old
            p.rows = oldrows
            p.alias = oldalias
            return False

        def publish(key):
            if (
                key in oldrows
                or key in p.numeric_leaves
                or any(k["result"] == key for k in p.numeric_joins)
            ):
                return
            if key in trial.proofs:
                node = trial.proofs[key]
                publish(node["left"])
                publish(node["right"])
                p.numeric_joins.append(node)
            else:
                u = next(
                    (u for u in registered if eid(u["start_ms"], u["end_ms"], u["text"]) == key),
                    None,
                )
                if u is None:
                    raise ValueError("New source has no original speech proof")
                parts = self.parts(u)
                p.numeric_leaves[key] = (
                    u.get("word_first", parts[0].get("first_word")),
                    u.get("word_last", parts[0].get("last_word")),
                    parts,
                )

        previous_leaves = dict(p.numeric_leaves)
        previous_joins = len(p.numeric_joins)
        try:
            for k in p.rows:
                publish(k)
        except (Unbound, ValueError):
            notes[:] = old
            p.rows = oldrows
            p.alias = oldalias
            p.numeric_leaves = previous_leaves
            del p.numeric_joins[previous_joins:]
            return False
        return True


class Unbound(Exception):
    """Insufficient independent support for a proposed extra clause."""
