"""Derive additional reader cards from corroborated, citation-bound observations."""

import hashlib
import json
from itertools import pairwise

from .configuration import extract


def _supports(passages, units, cards):
    result = []
    for passage in passages:
        start, end = passage["start_ms"], passage["end_ms"]
        owners = []
        for span, members, _ in cards:
            if not span["start_ms"] <= start < end <= span["end_ms"]:
                continue
            source_units = (units[i] for i, _ in members)
            overlaps = sorted(
                (u["start_ms"], u["end_ms"])
                for u in source_units
                if u.get("proof")
                and u.get("origin") in {"asr", "subtitle"}
                and u["start_ms"] < end
                and start < u["end_ms"]
            )
            if (
                overlaps
                and overlaps[0][0] <= start
                and end <= overlaps[-1][1]
                and all(b[0] - a[1] <= 1600 for a, b in pairwise(overlaps))
            ):
                owners.append(span["evidence_id"])
        if len(owners) != 1:
            return []
        result.append(dict(passage, evidence_id=owners[0]))
    return result


def configuration_cards(units, cards, words, alternate_words, video_sha256):
    """Propose a configuration relation only when both acoustic readings and citations agree."""
    bodies = {"\n".join(text for _, text in members) for _, members, _ in cards}
    results = []
    for entry in extract(words, alternate_words):
        support = _supports(entry["passages"], units, cards)
        evidence_ids = list(dict.fromkeys(p["evidence_id"] for p in support))
        if len(evidence_ids) < 2:
            continue
        if entry["lang"] == "zh":
            body = (
                f"演示用的{entry['role']}在结构上作了简化。"
                f"当前构型保留了{entry['keep']}，省略了{entry['omit']}。"
            )
            question = "本次演示使用什么构型？"
        else:
            body = (
                f"The demonstrated {entry['role']} is a simplified representation in this respect. "
                f"The configuration shown includes the {entry['keep']} "
                f"and omits the {entry['omit']}."
            )
            question = "What configuration is demonstrated?"
        if body in bodies:
            continue
        fingerprint = json.dumps([video_sha256, support], sort_keys=True).encode()
        ident = "relation_" + hashlib.sha256(fingerprint).hexdigest()[:16]
        results.append(
            dict(
                knowledge_item_id=ident,
                body=body,
                question=question,
                evidence_ids=evidence_ids,
                support=support,
            )
        )
        bodies.add(body)
    return results
