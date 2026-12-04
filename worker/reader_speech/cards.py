"""Group continuous source passages and retain evidence within the wire budget."""

import json
import re
from collections import defaultdict

from .lexical import ACTION, DEFINITION, NUMBER, PREFIX, REASON, RELATION, TOKEN

HOUSE = re.compile(
    r"\b(?:my name is|i(?:'m| am) (?:a |an )?(?:graduate student|"
    r"professor|lecturer)|part of the .{0,60} video series|thanks for "
    r"(?:watching|listening)|thank you for|we hope (?:you|that you)|"
    r"before watching this video|after watching this video|after you "
    r"watch this video|by the end of (?:this|the) video|today,? (?:we "
    r"are|i am|we're|i'm) going to talk|we(?:'ll| will) come back to "
    r"(?:this|your) list|pause (?:the|this) video (?:here|now)?(?: and "
    r"(?:discuss|compare) (?:your|the) (?:answer|list).*)?[.!]?$)",
    re.I,
)
ASIDE = re.compile(
    r"^(?:(?:okay|ok|well|now|so|yes|sure|no|exactly|indeed|right|"
    r"correct|of course|great|interesting|let's see|you can see this|"
    r"let's continue|pause|pause the video here)[.,! ?]*)+$",
    re.I,
)
FRAMING = re.compile(
    r"^(?:(?:we (?:can|could|will) (?:therefore |now )?(?:see|observe|"
    r"notice|conclude) that|as (?:we|you) (?:have )?(?:just )?(?:seen|"
    r"noticed)|it (?:turns out|is (?:important|interesting) to note) "
    r"that|let us (?:now )?recall that|you might (?:recall|remember) "
    r"that|the (?:correct )?answer (?:here )?is that|here (?:you|we) "
    r"(?:can )?see that|this (?:demonstration|example) shows that|"
    r"i(?:'d| would) like you to|i(?:'d| would) like to ask you "
    r"to)[,:]?\s+)+",
    re.I,
)
TRANSITIONS = re.compile(r"\s*\[(?:pause|music|applause)\]\s*", re.I)


def body_text(text):
    t = text.strip()
    if HOUSE.search(t) or ASIDE.fullmatch(t):
        # Retain concrete activities and findings when a leading or trailing prompt shares the
        # sentence.
        if not (
            NUMBER.search(t)
            or REASON.search(t)
            or DEFINITION.search(t)
            or re.search(
                r"\b(?:calculate|determine|draw|identify|list|predict|compare|solve|"
                r"justify|sketch|explain)\b",
                t,
                re.I,
            )
        ):
            return ""
        if re.match(
            r"^(?:my name is|before watching|after watching|by the end of|after "
            r"you watch|this video is part)",
            t,
            re.I,
        ):
            return ""
    t = FRAMING.sub("", PREFIX.sub("", t)).strip()
    t = re.sub(
        r"^(?:consider the following example|now consider the following)[,:]\s*", "", t, flags=re.I
    )
    if t.startswith("[Pause]"):
        t = t[7:].lstrip()
    if t.endswith("[Pause]"):
        t = t[:-7].rstrip()
    if not t.strip(" .,?!'") or ASIDE.fullmatch(t):
        return ""
    return t


def strength(t):
    return (
        1.0
        + 2.5 * bool(NUMBER.search(t))
        + 1.4 * bool(RELATION.search(t))
        + 1.4 * bool(REASON.search(t))
        + 1.2 * bool(ACTION.search(t))
        + 1.7 * bool(DEFINITION.search(t))
    )


def make_cards(units, verbatim=None):
    seen = set()
    selected = {}
    for i, u in enumerate(units):
        t = (verbatim or {}).get(u["text"], body_text(u["text"]))
        k = tuple(w.lower() for w in TOKEN.findall(t))
        if not k or k in seen:
            continue
        seen.add(k)
        selected[i] = t
    islands = defaultdict(list)
    for i in selected:
        islands[units[i]["island"]].append(i)
    parts = list(islands.values())
    budget_dropped = []
    if len(parts) > 32:
        # Unverified intervening speech forbids combining disconnected evidence.
        candidates = sorted(
            parts,
            key=lambda g: (
                sum(strength(selected[i]) * min(2, len(TOKEN.findall(selected[i])) / 9) for i in g),
                -g[0],
            ),
            reverse=True,
        )
        budget_dropped = [i for g in candidates[32:] for i in g]
        parts = sorted(candidates[:32], key=lambda g: g[0])
    # Split long verified passages at the strongest available discourse / acoustic boundary.
    while len(parts) < 32:
        opportunities = []
        for j, part in enumerate(parts):
            if len(part) < 2:
                continue
            a, b = units[part[0]]["start_ms"], units[part[-1]]["end_ms"]
            if b - a < 34000:
                continue
            for pos in range(1, len(part)):
                left, right = part[pos - 1], part[pos]
                t = units[right]["start_ms"]
                edge = min(t - a, b - t)
                if edge < 6500:
                    continue
                pause = max(0, t - units[left]["end_ms"])
                # Keep short adjacent answers with their preceding question.
                penalty = 7500 if selected[left].endswith("?") else 0
                opportunities.append((edge + min(pause, 3000) * 1.6 - penalty, j, pos))
        if not opportunities:
            break
        _, j, pos = max(opportunities)
        parts[j : j + 1] = [parts[j][:pos], parts[j][pos:]]

    def generate(part):
        lo, hi = part[0], part[-1]
        group = units[lo : hi + 1]
        if len({u["island"] for u in group}) != 1:
            raise ValueError("Discontinuous evidence")
        if any(
            y["start_ms"] < x["start_ms"] or y["start_ms"] - x["end_ms"] > 3200
            for x, y in zip(group, group[1:], strict=False)
        ):
            raise ValueError("Discontinuous source clock")
        start, end = group[0]["start_ms"], group[-1]["end_ms"]
        s = dict(
            evidence_id=f"speech_{group[0]['word_first']:05}_{group[-1]['word_last']:05}",
            start_ms=start,
            end_ms=end,
            text=" ".join(v["text"] for v in group),
            origin="asr" if any(v["origin"] == "asr" for v in group) else "subtitle",
            confidence=None,
        )
        good = [(i, selected[i]) for i in part]
        for i, t in good:
            if t not in units[i]["text"] or t not in s["text"]:
                raise ValueError("Claim detached from source")
        return s, good, list(range(lo, hi + 1))

    cards = [generate(p) for p in parts]
    return cards, budget_dropped


def bounded_cards(units, header, verbatim=None):
    cards, _ = make_cards(units, verbatim)

    def packed():
        return json.dumps(
            dict(
                **header,
                total_segments=len(cards),
                evidence=[dict(s, text_truncated=False) for s, _, _ in cards],
            ),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()

    while cards and len(packed()) > 32768:
        index = min(
            range(len(cards)),
            key=lambda j: sum(strength(t) for _, t in cards[j][1])
            / len(cards[j][0]["text"].encode()),
        )
        cards.pop(index)
    return cards
