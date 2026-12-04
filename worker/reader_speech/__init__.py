"""Build acoustic source units and bounded base cards from original-source observations."""

import json

from .alignment import verified_sources
from .arithmetic import repair
from .cards import bounded_cards, make_cards
from .clauses import recover_units
from .gaps import additions, contrast_units, islandize
from .matching import norm, protected
from .prerequisite import complete_prerequisite


def _claims(cards, units):
    return {
        (body, units[index]["start_ms"], units[index]["end_ms"])
        for _, members, _ in cards
        for index, body in members
    }


def recover_speech(
    *,
    transcript,
    alignment,
    words,
    alternate_words,
    screens,
    embedded,
    acoustic_windows,
    alternate_windows,
    local_windows,
    contrast_windows,
    header,
):
    """Return verified word-clock units and the base selector's citation groups.

    The caller binds observations to the input media and exact subtitle digest before calling.
    This computation accepts no note, previous output, question, rubric, or course identifier.
    """
    cues = transcript["segments"]
    if len(cues) != len(alignment) or any(
        (row["index"], row["original_start_ms"], row["original_end_ms"])
        != (index, cue["start_ms"], cue["end_ms"])
        for index, (cue, row) in enumerate(zip(cues, alignment, strict=True), 1)
    ):
        raise ValueError("Caption clock does not match speech alignment")
    original, missing = verified_sources(cues, alignment, words, alternate_words, screens, embedded)
    allow = complete_prerequisite(original, words, alternate_words, norm, protected)
    original, missing = recover_units(
        original, missing, cues, alignment, words, alternate_words, embedded
    )
    original, _, _ = repair(acoustic_windows, alternate_windows, original, missing, words)
    base = bounded_cards(original, header, {text: text for text in allow})
    old = _claims(base, original)
    by_time = {(a, b): text for text, a, b in old}
    verbatim = {
        unit["text"]: by_time[unit["start_ms"], unit["end_ms"]]
        for unit in original
        if (unit["start_ms"], unit["end_ms"]) in by_time
    }
    candidates = additions(original, words, alternate_words, local_windows)
    if callable(contrast_windows):
        contrast_windows = contrast_windows(original, words)
    for row in contrast_windows:
        candidates.extend(contrast_units(row, words, alternate_words))
    accepted = []
    occupied = {i for u in original for i in range(u["word_first"], u["word_last"] + 1)}
    for proposal in candidates:
        indexes = range(proposal["word_first"], proposal["word_last"] + 1)
        if occupied.intersection(indexes) or any(
            unit["start_ms"] < proposal["end_ms"] and proposal["start_ms"] < unit["end_ms"]
            for unit in original + accepted
        ):
            continue
        trial = islandize(original + accepted + [proposal], words)
        cards, _ = make_cards(trial, verbatim)
        claims = _claims(cards, trial)
        size = (
            sum(
                len(json.dumps(dict(segment, text_truncated=False), ensure_ascii=False).encode())
                + 2
                for segment, _, _ in cards
            )
            + 700
        )
        if (
            old <= claims
            and size <= 32768
            and (proposal["text"], proposal["start_ms"], proposal["end_ms"]) in claims
        ):
            accepted.append(proposal)
            occupied.update(indexes)
    units = islandize(original + accepted, words)
    return units, bounded_cards(units, header, verbatim)
