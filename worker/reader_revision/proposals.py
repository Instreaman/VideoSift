"""Extract verified, locally scoped educational language without course-specific terms."""

import re

WORDS = re.compile(r"[\w]+(?:['’-][\w]+)*", re.UNICODE)
GOAL = re.compile(
    r"^(?:after|before|by the end of) (?:you |(?:watching|completing) |this |the |studying )", re.I
)
PREREQ = re.compile(
    r"\b(?:prerequisites?|assum(?:e|ed) (?:that )?you|(?:already|should|must|need "
    r"to) (?:be familiar with|know|understand)|you (?:need|will need) (?:to know|an? "
    r"understanding of)|before .{0,32}(?:know|understand))\b",
    re.I,
)
ANSWER = re.compile(r"^(?:yes|no|true|false|exactly|correct|incorrect)[.!? ]*$", re.I)
TEACHING = re.compile(
    r"\b(?:when|if|must|requires?|because|means?|equals?|remains?|results?|changes?|"
    r"causes?|shifts?|forces?|reduces?|increases?|decreases?|depends?|transfers?|"
    r"converts?|represents?|implies?|affects?)\b",
    re.I,
)
INTRO = re.compile(
    r"\b(?:my name is|video series|pause the video|let.s continue|take a look|your "
    r"teacher|your partner|switch partners|next clip|last video|one more time|watch "
    r"the video)\b",
    re.I,
)
GENERIC = re.compile(
    r"^(?:\[.*?\]\s*)?(?:okay|yes|no|all right|right|sure|fine|so|now|that.s it|one "
    r"more time|one over|thank you|good job)[.! ,?-]*$",
    re.I,
)
SCOPE = re.compile(
    r"\b(?:what if|if (?:we|you)|suppose|assume|consider|defined?|choose|pick|"
    r"scenario|example|instead)\b",
    re.I,
)


def proposals(units, displayed, dropped):
    with_times = {(r["start_ms"], r["end_ms"]) for r in displayed}
    results = []
    for i, u in enumerate(units):
        text = u["text"].strip()
        if (u["start_ms"], u["end_ms"]) in with_times:
            continue
        if GOAL.search(text):
            # A lecturer may append a factual predicate after a learning objective.
            tail = re.split(r"[:;—]", text, maxsplit=1)
            if len(tail) == 2 and len(WORDS.findall(tail[1])) >= 5 and TEACHING.search(tail[1]):
                results.append((1, "factual_clause_in_framing", [(i, tail[1].strip())]))
                continue
        if PREREQ.search(text) and len(WORDS.findall(text)) >= 5:
            results.append((1, "prerequisite", [(i, text)]))
            continue
        if ANSWER.fullmatch(text) or text.endswith("?"):
            question_idx = i - 1 if ANSWER.fullmatch(text) else i
            if question_idx < 0 or question_idx + 1 >= len(units):
                continue
            q, a = units[question_idx : question_idx + 2]
            if (
                q["island"] != a["island"]
                or not q["text"].rstrip().endswith("?")
                or not re.match(r"^(?:yes|no|true|false|correct|incorrect)\b", a["text"], re.I)
                or a["start_ms"] - q["end_ms"] > 4000
            ):
                continue
            group = [(question_idx, q["text"]), (question_idx + 1, a["text"])]
            for prior in range(question_idx - 1, max(-1, question_idx - 4), -1):
                v = units[prior]
                if (
                    v["island"] != q["island"]
                    or q["start_ms"] - v["end_ms"] > 16000
                    or v["text"].endswith("?")
                    and not SCOPE.search(v["text"])
                ):
                    break
                if SCOPE.search(v["text"]):
                    group.insert(0, (prior, v["text"]))
                    break
            results.append((0, "local_question_and_answer", group))
            continue
        if (
            i in dropped
            and len(WORDS.findall(text)) >= 5
            and not INTRO.search(text)
            and not GENERIC.fullmatch(text)
            and not text.endswith("?")
            and TEACHING.search(text)
        ):
            results.append((2, "confirmed_relation_lost_to_citation_limit", [(i, text)]))
    return sorted(results, key=lambda v: (v[0], v[2][0][0]))
