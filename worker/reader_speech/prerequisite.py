"""Restore a corroborated prerequisite and its ending."""

import re
from difflib import SequenceMatcher

PREFIX = re.compile(
    r"^before (?:watching|starting|beginning) (?:this|the) (?:video|"
    r"lesson|course|lecture|module),? (?:you|students|learners) "
    r"(?:should|must|need to) (?:already )?(?:be familiar with|know|"
    r"understand|be able to)\b",
    re.I,
)


def get_allowed(units, first, second, norm, protected):
    allowed = set()
    for u in units:
        if u["origin"] != "subtitle" or not PREFIX.search(u["text"]):
            continue
        query = norm(u["text"])
        for words in (first, second):
            heard = norm(
                " ".join(
                    w[0] for w in words if u["start_ms"] - 120 <= w[1] and w[2] <= u["end_ms"] + 120
                )
            )
            if (
                protected(query) == protected(heard)
                and SequenceMatcher(None, query, heard, autojunk=False).ratio() >= 0.84
            ):
                allowed.add(u["text"])
                break
    return allowed


def complete_prerequisite(units, first, second, norm, protected):
    candidates = get_allowed(units, first, second, norm, protected)
    keep = set()
    for unit in units:
        text = unit["text"]
        if text not in candidates:
            continue
        tail = norm(text)[-2:]
        for words in (first, second):
            heard = norm(
                " ".join(w[0] for w in words if unit["start_ms"] <= w[1] and w[2] <= unit["end_ms"])
            )
            if tail == heard[-2:]:
                keep.add(text)
                break
    return keep
