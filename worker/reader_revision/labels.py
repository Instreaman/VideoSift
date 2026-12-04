"""Correct disputed authored units only with the acoustic, arithmetic and filmed-label evidence."""

from .budget import identifier
from .dimensions import (
    acoustic_conflicts,
    board_label,
    board_units,
    multiply_support,
    quantity_witness,
)
from .packet import mark_change


class MissingLabels(Exception):
    def __init__(self, times):
        self.times = times


def corroborate(rows, label, symbol):
    if any(v != symbol for ms, lines in rows for v, _ in board_units(lines, label)):
        return []
    matches = [ms for ms, lines in rows if board_label(lines, label, symbol)]
    return matches if len(matches) >= 2 and max(matches) - min(matches) >= 500 else []


def apply_labels(notes, pool, units, observations, visual, video):
    original = {
        (u["start_ms"], u["end_ms"], u["text"]): u for u in units if u["origin"] == "subtitle"
    }
    first, second = observations["words"], observations["alternate_words"]
    registered = {v["target_ms"]: v for v in visual.get("label_readings", [])}
    clock = dict(visual.get("packet_spans", []))
    protected = []
    for note in notes:
        for ctx in list(note["support"]):
            s, e, old = ctx["start_ms"], ctx["end_ms"], ctx["text"]
            if (s, e, old) not in original or old not in note["body"]:
                continue
            differences = acoustic_conflicts(old, s, e, first, second)
            if len(differences) != 1:
                continue
            diff = differences[0]
            when, unit = diff["start_ms"], diff["symbol"]
            q = quantity_witness(first, second, when, unit)
            source = []
            if q and all(multiply_support(words, when, unit) for words in (first, second)):
                frame_times = corroborate(
                    [
                        (ms, lines)
                        for ms, lines in observations["screens"]
                        if q[1] - 3000 <= ms <= when + 1400
                    ],
                    q[0],
                    unit,
                )
                first_pass = frame_times[:4]
                pending = [t for t in first_pass if t not in registered]
                if pending:
                    raise MissingLabels(pending)
                second_pass = [(registered[t]["pts_ms"], registered[t]["text"]) for t in first_pass]
                ok = corroborate(second_pass, q[0], unit)
                if ok:
                    if when not in registered:
                        raise MissingLabels([when])
                    source = [registered[t] for t in first_pass if registered[t]["pts_ms"] in ok]
                    source.append(registered[when])
            figures = []
            if source:
                raw = diff["spoken"]
                if old[diff["char_start"]].isupper():
                    raw = raw.capitalize()
                replacement = (
                    "Verified against the recording and the original image. "
                    + old[: diff["char_start"]]
                    + raw
                    + old[diff["char_end"] :]
                )

                def attach(source=source):
                    result = []
                    for f in source:
                        a, b, h = f["pts_ms"], f["end_ms"], f["frame_sha256"]
                        if clock.get(a) != b:
                            raise ValueError("Correction frame outside original clock")
                        eid = pool.contained(a, b)
                        if not eid:
                            eid = pool.insert(
                                dict(
                                    evidence_id=identifier("frame", video, a, h),
                                    kind="video_frame",
                                    quote=f"Original video frame at {a / 1000:.3f} s; SHA-256 {h}.",
                                    start_ms=a,
                                    end_ms=b,
                                )
                            )
                        if not eid:
                            return None
                        result.append(dict(evidence_id=eid, pts_ms=a, end_ms=b, frame_sha256=h))
                    return result

                figures = pool.transaction(attach)
                if figures:
                    note["figures"].extend(figures)
                    note["evidence_ids"] = list(
                        dict.fromkeys(note["evidence_ids"] + [v["evidence_id"] for v in figures])
                    )
                else:
                    source = []
            if not source:
                replacement = (
                    "The authored caption and the recording disagree "
                    "here. The disputed wording is withheld pending "
                    "verification."
                )
            note["body"] = note["body"].replace(old, replacement)
            note["question"] = note["question"].replace(old, replacement)
            if note["question"] == replacement:
                note["question"] = "What does the verified source establish?"
            mark_change(
                note,
                "unit_correction" if source else "unit_dispute",
                replacement,
                [ctx],
                figures or [],
            )
            protected.append((s, e))
    return protected
