"""Register measured observations and verified board passages without replacing source quotes."""

import copy

import numpy as np

from .budget import identifier
from .derivations import derivations, infer
from .packet import mark_change


def speech_claims(pool, units, original_cards):
    out = []
    members = (member for rec in original_cards for member in rec["members"])
    for m in members:
        u = dict(units[m["unit_index"]], text=m["text"])
        if not u.get("proof"):
            continue
        owners = [
            r["evidence_id"]
            for r in pool.rows.values()
            if r["kind"] == "speech"
            and r["start_ms"] <= u["start_ms"] < u["end_ms"] <= r["end_ms"]
            and u["text"] in r["quote"]
        ]
        if len(owners) == 1:
            out.append(dict(u, evidence_id=owners[0]))
    return out


def measurements(observations, claimed, pool, video, apply):
    accepted = []
    for group in observations:
        frames = group["frames"]
        if len(frames) not in {2, 3} or not all(
            a["pts_ms"] < b["pts_ms"] for a, b in zip(frames, frames[1:], strict=False)
        ):
            raise ValueError("Invalid comparative observation")
        if not all(f["pts_ms"] < f["end_ms"] for f in frames):
            raise ValueError("Invalid source frame duration")
        first, last = frames[0]["pts_ms"], frames[-1]["pts_ms"]
        if (first, last) != (group["start_ms"], group["end_ms"]):
            raise ValueError("Mismatched observation end points")
        if any((first, last) == x for x in accepted):
            continue

        def offer(frames=frames, first=first, last=last):
            views = []
            support = []
            for f in frames:
                eid = pool.contained(f["pts_ms"], f["end_ms"])
                if not eid:
                    # A source frame is admitted only when the native citation budget has space.
                    eid = pool.insert(
                        dict(
                            evidence_id=identifier("frame", video, f["pts_ms"], f["frame_sha256"]),
                            kind="video_frame",
                            start_ms=f["pts_ms"],
                            end_ms=f["end_ms"],
                            quote=(
                                f"Original video frame at {f['pts_ms'] / 1000:.3f} s; "
                                f"SHA-256 {f['frame_sha256']}."
                            ),
                        )
                    )
                if not eid:
                    return None
                views.append(dict(f, evidence_id=eid))
                t = f["pts_ms"]
                candidates = sorted(
                    claimed,
                    key=lambda c: (
                        max(0, c["start_ms"] - t, t - c["end_ms"]),
                        abs(t - (c["start_ms"] + c["end_ms"]) / 2),
                    ),
                )
                if candidates:
                    c = candidates[0]
                    if max(0, c["start_ms"] - t, t - c["end_ms"]) <= 18000 and c not in support:
                        support.append(c)
            if last - first <= 90000:
                questions = [
                    c
                    for c in claimed
                    if first < c["start_ms"] < c["end_ms"] < last
                    and c["text"].rstrip().endswith("?")
                ]
                if questions and questions[0] not in support:
                    support.append(dict(questions[0], role="intervening_question"))
            support = sorted(support, key=lambda c: c["start_ms"])
            lead = "Selected views of a display. "
            labels = ["First", "Last"] if len(views) == 2 else ["First", "Intermediate", "Last"]
            body = lead + " ".join(
                f"{label} observation at {v['pts_ms'] / 1000:.3f} s."
                for label, v in zip(labels, views, strict=True)
            )
            for c in support:
                label = "Question between observations" if c.get("role") else "Nearby speech"
                body += (
                    f" {label} ({c['start_ms'] / 1000:.3f}–{c['end_ms'] / 1000:.3f} s). "
                    + c["text"]
                )
            card = dict(
                knowledge_item_id=identifier(
                    "observation", video, tuple(x["pts_ms"] for x in views)
                ),
                kind="measurement",
                body=body,
                question="What is visible at each of the indicated times?",
                start_ms=first,
                end_ms=views[-1]["end_ms"],
                support=[dict(c) for c in support],
                evidence_ids=list(dict.fromkeys(v["evidence_id"] for v in views + support)),
                figures=views,
            )
            mark_change(card, "measurement_sequence", body, support, views, spans=support)
            return card

        if apply(offer):
            accepted.append((first, last))


def apply_boards(notes, pool, units, original_cards, scenes, fits, frame_records, withheld=()):
    """Change a note only when both the visual and original-word bindings fit."""
    claims = [
        c
        for c in speech_claims(pool, units, original_cards)
        if not any(c["start_ms"] < b and a < c["end_ms"] for a, b in withheld)
    ]
    offers = infer(claims, units)
    offers.extend(
        e
        for e in derivations(claims)
        if e["score"] >= 10 and any(e["at"]["text"] in n["body"] for n in notes)
    )
    quota = min(3, max(1, (max((u["end_ms"] for u in units), default=0) + 719999) // 720000))
    added = []
    looks = []
    protected = []
    for ev in offers:
        at = ev["at"]
        s, e = at["start_ms"], at["end_ms"]
        der = ev["kind"] == "derivation"
        if der and (len(added) >= quota or any(abs(s - z) < 180000 for z in added)):
            continue
        ids = [
            i
            for i, n in enumerate(notes)
            if at["text"] in n["body"]
            and at["evidence_id"] in [pool.resolve(k) for k in n["evidence_ids"]]
        ]
        if not ids:
            continue
        interval = (
            (max(ev["begin"], s - 5000), min(ev["end"], max(e, s + 15000))) if der else (s, e)
        )
        view = scenes.choose(pool.rows[at["evidence_id"]], at, interval)
        if not view:
            continue
        fig, appearance, clip = view
        if der and (
            not clip
            or any(
                np.abs(appearance.astype(np.int16) - x.astype(np.int16)).mean() < 5 for x in looks
            )
        ):
            continue
        supports = []
        for u in [at, *ev["witness"]]:
            row = {k: u[k] for k in ("evidence_id", "start_ms", "end_ms", "text")}
            if row not in supports:
                supports.append(row)
        fig = dict(fig, evidence_id=at["evidence_id"])
        if clip:
            fig["clip"] = list(clip)
        if der:
            ids = ids[:1]
        saved = {i: copy.deepcopy(notes[i]) for i in ids}
        for i in ids:
            n = notes[i]
            if der:
                missing = [v["text"] for v in supports if v["text"] not in n["body"]]
                if missing:
                    n["body"] += "\n" + " ".join(missing)
            else:
                n["body"] = n["body"].replace(at["text"], ev["body"])
                n["question"] = n["question"].replace(at["text"], ev["body"])
            n["evidence_ids"] = list(
                dict.fromkeys(n["evidence_ids"] + [v["evidence_id"] for v in supports])
            )
            n["support"].extend(dict(v) for v in supports if v not in n["support"])
        notes[ids[0]]["figures"].append(fig)
        frame_records.append(fig)
        for i in ids:
            n = notes[i]
            text = (n["body"][len(saved[i]["body"]) :].lstrip("\n") or None) if der else ev["body"]
            mark_change(n, ev["kind"], text, supports, [fig] if i == ids[0] else [])
        if not fits():
            frame_records.pop()
            for i, n in saved.items():
                notes[i] = n
            continue
        looks.append(appearance)
        if der:
            added.append(s)
        else:
            protected.extend((u["start_ms"], u["end_ms"]) for u in supports)
    return protected
