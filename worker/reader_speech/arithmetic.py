"""Match arithmetic in authored subtitles and two timed decodes."""

import ast
import operator
import re
from bisect import bisect_left, bisect_right
from fractions import Fraction

from . import clauses as spoken

LEX = re.compile(
    r"\d+/\d+|(?:\d+\.\d+|\.\d+)|\d+(?:st|nd|rd|th)\b|\d+|[a-z]+(?:'[a-z]+)?|[%+=*/<>^×÷−²³−-]",
    re.I,
)
ARITH = re.compile(
    r"(?:\(?[0-9.]+[()0-9.*/+\s−×÷-]*(?:(?:divided by|multiplied by|"
    r"times|plus|minus)\s*[()0-9.*/+\s−×÷-]+)*)$",
    re.I,
)
MATH_RUN = re.compile(r"\([0-9.][\d.()*/+^×÷−-]{5,}\)")
POINT = re.compile(r"(?i)\s-\s(?=(?:less|more|greater|fewer) than\b)")
OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
DEICTIC = (
    ("given", "by", "the", "following", "expression"),
    ("given", "by", "the", "following", "equation"),
    ("given", "by", "the", "following", "formula"),
    ("shown", "by", "this", "expression"),
    ("shown", "in", "the", "following", "equation"),
)


def lexical(text):
    text = POINT.sub(lambda m: " " * len(m[0]), text.lower().replace("’", "'"))
    items = []
    for m in LEX.finditer(text):
        val = m[0]
        parts = []
        if "/" in val and val != "/":
            parts = [val]
        elif re.fullmatch(r"\.\d+", val):
            parts = ["0" + val]
        elif re.fullmatch(r"\d+\.\d+", val):
            parts = [val]
        else:
            parts = (
                spoken.basic(val)
                if val not in ("-", "−", "^")
                else [{"−": "minus", "-": "minus", "^": "power"}[val]]
            )
        items.extend((part, m.start(), m.end()) for part in parts)
    return spoken.canonical(items)


def evaluated(expr):
    lookup = {
        "divided by": "/",
        "multiplied by": "*",
        "times": "*",
        "plus": "+",
        "minus": "-",
        "×": "*",
        "÷": "/",
        "−": "-",
    }
    for a, b in lookup.items():
        expr = expr.replace(a, b)
    if len(expr) > 130 or not re.fullmatch(r"[0-9.()/*+\s-]+", expr):
        return None

    def visit(n):
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return Fraction(str(n.value))
        if type(n) is ast.BinOp and type(n.op) in OPS:
            return OPS[type(n.op)](visit(n.left), visit(n.right))
        raise ValueError

    try:
        return visit(ast.parse(expr.strip(), mode="eval").body)
    except (SyntaxError, ValueError, ZeroDivisionError):
        return None


def author_grouping_ok(text):
    if "(" not in text and ")" not in text:
        return True
    m = re.search(r",?\s*which works out to\s+(\d+(?:/\d+|\.\d+)?)(?:[.! ]|$)", text, re.I)
    if not m:
        return False
    lhs = ARITH.search(text[: m.start()].rstrip(" ,"))
    rhs = evaluated(m[1])
    return bool(lhs and rhs is not None and evaluated(lhs[0]) == rhs)


def all_hits(hay, needle):
    return [i for i in range(len(hay) - len(needle) + 1) if hay[i : i + len(needle)] == needle]


def span(window, pieces, lo, hi):
    raw = "".join(window["tokens"])
    edges = []
    n = 0
    for t in window["tokens"]:
        n += len(t)
        edges.append(n)
    start_char, end_char = pieces[lo][1], pieces[hi - 1][2]
    first = bisect_right(edges, start_char)
    last = bisect_right(edges, end_char - 1)
    ts = window["times_ms"]
    begin = ts[first]
    end = min(
        window["end_ms"], ts[last] + 420, ts[last + 1] if last + 1 < len(ts) else window["end_ms"]
    )
    if end <= begin or any(
        b - a > 2000 for a, b in zip(ts[first:last], ts[first + 1 : last + 1], strict=False)
    ):
        return None
    return dict(
        start_ms=begin,
        end_ms=end,
        spoken=raw[start_char:end_char],
        window_start_ms=window["start_ms"],
        use_itn=window["use_itn"],
    )


def proposals(text):
    if author_grouping_ok(text):
        yield ("authored", text, None, None)
    for match in MATH_RUN.finditer(text):
        before = text[: match.start()]
        after = text[match.end() :]
        if len(lexical(before)) >= 7 and len(lexical(after)) >= 5 and re.search(r"\d", after):
            yield ("spoken_deictic", text, before, after)


def detect(plan, window):
    mode, t, left, right = plan
    surface = "".join(window["tokens"])
    p = lexical(surface)
    v = [x for x, _, _ in p]
    if surface.strip().casefold() != window["text"].strip().casefold():
        return None
    if mode == "authored":
        q = [x for x, _, _ in lexical(t)]
        starts = all_hits(v, q)
        bounds = [(k, k + len(q)) for k in starts]
    else:
        a = [x for x, _, _ in lexical(left)]
        b = [x for x, _, _ in lexical(right)]
        bounds = []
        for k in all_hits(v, a):
            for j in all_hits(v, b):
                gap = tuple(v[k + len(a) : j])
                if gap in DEICTIC:
                    bounds.append((k, j + len(b)))
    return span(window, p, *bounds[0]) if len(bounds) == 1 else None


def agree(hits):
    eligible = [v for v in hits if v]
    for i, a in enumerate(eligible):
        for b in eligible[i + 1 :]:
            if (
                a["window_start_ms"] == b["window_start_ms"]
                or abs(a["start_ms"] - b["start_ms"]) > 550
                or abs(a["end_ms"] - b["end_ms"]) > 650
            ):
                continue
            if [t for t, _, _ in lexical(a["spoken"])] != [t for t, _, _ in lexical(b["spoken"])]:
                continue
            return a, b
    return None


NEXT_OPERATION = re.compile(
    r"^(?:we|you|then we|next we) (?:multiply|add|subtract|divide|"
    r"combine|sum) (?:these(?: (?:two )?(?:values|numbers|probabilities|"
    r"factors))?|them|the two (?:values|numbers|probabilities|"
    r"factors))(?=\s+(?:to get|to obtain|to find|and get|and obtain)|"
    r"[,;])",
    re.I,
)


def options(rows):
    for i, row in enumerate(rows):
        if i + 1 < len(rows):
            later = rows[i + 1]
            m = NEXT_OPERATION.match(later["text"])
            if (
                m
                and len(re.findall(r"\d+/\d+|\d+(?:\.\d+)?", row["text"])) == 2
                and later["first_cue"] <= row["last_cue"] + 1
                and later["start_ms"] <= row["end_ms"] + 1200
            ):
                yield dict(
                    row,
                    text=row["text"] + " " + m[0],
                    last_cue=later["last_cue"],
                    extra_window=f"{later['start_ms']}-{later['end_ms']}",
                    kind="adjacent_factors_and_operation",
                )
        yield row


def repair(cache, other, units, unknown, first):
    times = [w[1] for w in first]
    occupied = {i for u in units for i in range(u["word_first"], u["word_last"] + 1)}
    kept_wording = {u["text"] for u in units}
    statuses = []
    for row in options(cache["candidates"]):
        key = f"{row['start_ms']}-{row['end_ms']}"
        stage = dict(
            text=row["text"],
            first_cue=row["first_cue"],
            last_cue=row["last_cue"],
            author_range_ms=[row["start_ms"], row["end_ms"]],
            status="audio_not_confirmed",
        )
        statuses.append(stage)
        if row["text"] in kept_wording:
            stage["status"] = "already_in_baseline"
            continue
        windows = []
        for wkey in dict.fromkeys((key, row.get("extra_window", key))):
            windows.extend(cache["windows"].get(wkey, []))
            if wkey in other["windows"]:
                windows.append(other["windows"][wkey])
        for plan in proposals(row["text"]):
            pair = agree([detect(plan, w) for w in windows])
            if not pair:
                continue
            a, b = pair
            begin, end = a["start_ms"], a["end_ms"]
            if not row["start_ms"] - 1600 <= begin < end <= row["end_ms"] + 1800:
                continue
            li = bisect_left(times, begin - 50)
            ri = bisect_left(times, end - 35) - 1
            if li > ri or (li > 0 and first[li - 1][1] <= begin < first[li - 1][2] - 50):
                li = max(0, li - 1)
            if ri < li:
                continue
            if occupied.intersection(range(li, ri + 1)) or any(
                u["start_ms"] < end and u["end_ms"] > begin for u in units
            ):
                stage["status"] = "overlaps_existing_evidence"
                continue
            mode = plan[0]
            t = row["text"] if mode == "authored" else a["spoken"].rstrip(",.") + "."
            if not t.strip() or t in kept_wording:
                continue
            u = dict(
                text=t,
                start_ms=begin,
                end_ms=end,
                word_first=li,
                word_last=ri,
                official_first=row["first_cue"],
                official_last=row["last_cue"],
                origin="subtitle" if mode == "authored" else "asr",
                proof="matching_official_native_text_and_two_timed_local_aac_windows"
                if mode == "authored"
                else "two_timed_aac_readings_of_spoken_result_without_unspoken_screen_expression",
                source_record=row["source"],
                spoken_verification=[a, b],
                native_source_utterance=row["text"],
                matched_form=row.get("kind", mode),
            )
            units.append(u)
            occupied.update(range(li, ri + 1))
            kept_wording.add(t)
            stage.update(
                status="added",
                verified_as=mode,
                actual_interval_ms=[begin, end],
                acoustic_proofs=[a, b],
            )
            break
    units.sort(key=lambda u: u["word_first"])
    island = 0
    for i, u in enumerate(units):
        if i:
            p = units[i - 1]
            gap = first[p["word_last"] + 1 : u["word_first"]]
            if u["start_ms"] - p["end_ms"] > 3200 or any(
                w[0] not in {"ah", "um", "uh", "er", "the", "a", "an"} for w in gap
            ):
                island += 1
        u["island"] = island
    return units, unknown, statuses
