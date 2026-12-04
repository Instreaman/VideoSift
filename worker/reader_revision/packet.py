"""Lossless citation columns and compressed original-frame table; semantic claims stay readable."""

import base64
import json
import re
import zlib


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("Invalid source pixel digest")
    return base64.urlsafe_b64encode(bytes.fromhex(value)).decode().rstrip("=")


def mark_change(card, kind, text, support, figures, *, spans=(), question=None):
    """Record the source of the exact learner-facing change, including any new diagram."""
    atoms = [{k: s[k] for k in ("evidence_id", "start_ms", "end_ms")} for s in support]
    slots = []
    for f in figures:
        matches = [
            i
            for i, owner in enumerate(card["figures"])
            if owner["pts_ms"] == f["pts_ms"] and owner["frame_sha256"] == f["frame_sha256"]
        ]
        if not matches:
            raise ValueError("Revision refers to a missing original frame")
        slots.append(matches[-1])
    extent = []
    for s in spans:
        row = [s["start_ms"], s["end_ms"]]
        if s.get("role"):
            row.append(s["role"])
        extent.append(row)
    card.setdefault("revisions", []).append(
        dict(kind=kind, support=atoms, figures=slots, spans=extent, text=text, question=question)
    )


def literal_or_slices(text, supports, sources, rows, resolve):
    """Represent a verbatim passage once. Offsets address the authenticated UTF-8 quote."""
    if text is None:
        return None
    raw = text.encode()
    matches = []
    for witness in supports:
        excerpt = witness["text"].encode()
        if len(excerpt) < 20:
            continue
        idx = sources[resolve(witness["evidence_id"])]
        offset = rows[idx]["quote"].encode().find(excerpt)
        start = raw.find(excerpt)
        if offset >= 0 and start >= 0:
            matches.append((start, start + len(excerpt), idx, offset))
    ranges = []
    for a, b, idx, offset in sorted(set(matches), key=lambda m: (m[0] - m[1], m)):
        if not any(a < hi and lo < b for lo, hi, _, _ in ranges):
            ranges.append((a, b, idx, offset))
    parts = ["source_slices"]
    start = 0
    for a, b, idx, offset in sorted(ranges):
        if a > start:
            parts.append(raw[start:a].decode())
        parts.append([idx, offset, b - a])
        start = b
    if start < len(raw):
        parts.append(raw[start:].decode())
    return parts if ranges and len(packed(parts)) < len(packed(text)) else text


def inventory(header, rows, cards, regions, resolve, *, compact):
    raw = dict(**header, total_segments=len(rows), evidence=rows)
    expanded = []
    src = {r["evidence_id"]: i for i, r in enumerate(rows)}
    if not compact:
        attachments = []
        for card in cards:
            for f in card["figures"]:
                receipt = dict(f, evidence_id=resolve(f["evidence_id"]))
                receipt["image"] = "#frame-" + f["frame_sha256"]
                if "crop_sha256" in f:
                    receipt["crop"] = "#crop-" + f["crop_sha256"]
                attachments.append(receipt)
        for r, _ in regions:
            receipt = dict(r, evidence_id=resolve(r["evidence_id"]))
            receipt["image"] = "#crop-" + r["crop_sha256"]
            receipt["original_frame"] = "#frame-" + r["original_frame_sha256"]
            attachments.append(receipt)
        raw["visible_frame_attachments"] = attachments
        sequences = [
            dict(
                card=card["knowledge_item_id"],
                body=card["body"],
                support=[dict(p, evidence_id=resolve(p["evidence_id"])) for p in card["support"]],
                frames=[f["pts_ms"] for f in card["figures"]],
            )
            for card in cards
            if card["kind"] == "measurement"
        ]
        if sequences:
            raw["measurement_sequences"] = sequences
        return raw, expanded
    common = {r["kind"] for r in rows}
    raw["evidence"] = dict(
        codec="columns-r13",
        rows=[
            [r["evidence_id"], r["start_ms"], r["end_ms"] - r["start_ms"], r["quote"]]
            + ([] if len(common) == 1 else [r["kind"]])
            for r in rows
        ],
    )
    if len(common) == 1:
        raw["evidence"]["kind"] = next(iter(common))
    frames = []
    steps = []
    for ci, card in enumerate(cards):
        for f in card["figures"]:
            idx = src[resolve(f["evidence_id"])]
            ext = {k: f[k] for k in ("bbox", "clip", "notice") if k in f}
            if "crop_sha256" in f:
                ext["crop_sha256"] = digest(f["crop_sha256"])
            fields = set(f) - {
                "evidence_id",
                "pts_ms",
                "end_ms",
                "frame_sha256",
                "bbox",
                "crop_sha256",
                "clip",
                "notice",
            }
            if fields:
                raise ValueError("Unaccounted for visual source fields")
            frames.append(
                [
                    0,
                    idx,
                    ci,
                    f["pts_ms"] - rows[idx]["start_ms"],
                    f["end_ms"] - f["pts_ms"],
                    digest(f["frame_sha256"]),
                    ext or None,
                ]
            )
        for change in card.get("revisions", []):
            support = [dict(p, evidence_id=resolve(p["evidence_id"])) for p in change["support"]]
            record = dict(change, card=card["knowledge_item_id"], support=support)
            record.pop("stage", None)
            expanded.append(record)
            steps.append(
                [
                    record["card"],
                    record["kind"],
                    [[src[p["evidence_id"]], p["start_ms"], p["end_ms"]] for p in support],
                    record["figures"],
                    record["spans"],
                    (
                        record["text"]
                        if change.get("stage", 0) >= 12
                        else literal_or_slices(record["text"], card["support"], src, rows, resolve)
                    ),
                    record["question"],
                ]
            )
    for r, ci in regions:
        idx = src[resolve(r["evidence_id"])]
        frames.append(
            [
                1,
                idx,
                ci,
                r["timestamp_us"],
                r["bbox"],
                digest(r["crop_sha256"]),
                digest(r["crop_rgb_sha256"]),
                digest(r["model_input_sha256"]) if r["model_input_sha256"] else None,
            ]
        )
    # Earlier stages retain the fully readable source rows. The frozen numeric
    # stages introduce the reversible frame table and then citation columns.
    if compact < 13:
        raw["evidence"] = [dict(r) for r in rows]
        if compact == 12 and len(common) == 1:
            raw["default_evidence_kind"] = next(iter(common))
            for r in raw["evidence"]:
                del r["kind"]
    if compact == 6:
        # The board pass retains individually readable source receipts. An image
        # locator is derived from its full digest. The later argument pass is
        # the first one to replace these repeated fields with frame columns.
        raw["visible_frame_attachments"] = [
            dict(f, evidence_id=resolve(f["evidence_id"]), owner=ci)
            for ci, card in enumerate(cards)
            for f in card["figures"]
        ] + [dict(r, evidence_id=resolve(r["evidence_id"]), owner=ci) for r, ci in regions]
    elif frames:
        if compact >= 12:
            raw["frame_table_z85"] = base64.b85encode(zlib.compress(packed(frames), 9)).decode(
                "ascii"
            )
        else:
            # The readable argument-stage rows carry the original picture as
            # well as the crop. The later frame table resolves the same full
            # image from its authenticated presentation timestamp.
            for frame, (region, _) in zip(
                frames[len(frames) - len(regions) :], regions, strict=True
            ):
                frame.append(digest(region["original_frame_sha256"]))
            raw["visible_frames_v2"] = frames
    if steps:
        raw["revision_steps"] = steps
    return raw, expanded
