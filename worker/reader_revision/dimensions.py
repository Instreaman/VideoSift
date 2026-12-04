"""Conservative, source-independent checks for an explicitly stated scalar unit."""

import re
from difflib import SequenceMatcher

UNIT_GROUPS = {
    "m": ("length", "meter metre"),
    "s": ("time", "second"),
    "kg": ("mass", "kilogram"),
    "g": ("mass", "gram"),
    "cm": ("length", "centimeter centimetre"),
    "mm": ("length", "millimeter millimetre"),
    "km": ("length", "kilometer kilometre"),
    "ms": ("time", "millisecond"),
    "min": ("time", "minute"),
    "h": ("time", "hour"),
    "N": ("force", "newton"),
    "J": ("energy", "joule"),
    "W": ("power", "watt"),
    "A": ("current", "ampere"),
    "V": ("voltage", "volt"),
    "K": ("temperature", "kelvin"),
    "Hz": ("frequency", "hertz"),
    "Pa": ("pressure", "pascal"),
}
SPOKEN = {
    variant: symbol
    for symbol, (_, names) in UNIT_GROUPS.items()
    for name in names.split()
    for variant in (name, name + "s")
}
WORD = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?|\d+(?:\.\d+)?|[/^²³]")
RISK = {
    "not",
    "never",
    "if",
    "unless",
    "perhaps",
    "possibly",
    "maybe",
    "suppose",
    "instead",
    "approximately",
    "or",
    "negative",
}
COMPOUND = {"per", "times", "squared", "cubed", "over", "/", "^", "²", "³", "square", "cubic"}
GENERIC = {
    "it",
    "this",
    "that",
    "answer",
    "result",
    "one",
    "we",
    "quantity",
    "unit",
    "units",
    "which",
    "number",
    "term",
    "variable",
    "value",
}


def words(text):
    return [m.group().lower() for m in WORD.finditer(text)]


def window(source, a, b):
    return [(str(w).lower(), s, e) for w, s, e, *_ in source if a <= s < b]


def locate(first, left, right, lo, hi):
    seq = window(first, lo - 400, hi + 1200)
    out = []
    before = left[-4:]
    for i in range(len(before), len(seq)):
        token, s, e = seq[i]
        if (
            s > hi + 180
            or token not in SPOKEN
            or [v[0] for v in seq[i - len(before) : i]] != before
        ):
            continue
        after = [v[0] for v in seq[i + 1 : i + 1 + len(right)]]
        following = seq[i + 1][0] if i + 1 < len(seq) else None
        if after != right or following in COMPOUND:
            continue
        out.append((token, s, e))
    return out[0] if len(out) == 1 else None


def acoustic_conflicts(text, lo, hi, first, second):
    tokens = list(WORD.finditer(text))
    norm = [t.group().lower() for t in tokens]
    findings = []
    for i, token in enumerate(norm):
        if token not in SPOKEN or i < 4 or norm[i - 2 : i] != ["units", "of"]:
            continue
        right = norm[i + 1 : i + 3]
        if norm[i - 4 : i - 2] not in (
            ["end", "in"],
            ["up", "with"],
            ["left", "with"],
            ["gives", "the"],
            ["us", "the"],
            ["measured", "in"],
        ):
            continue
        if set(norm[max(0, i - 11) : i]) & RISK or set(right[:1]) & COMPOUND:
            continue
        matches = [locate(src, norm[:i], right, lo, hi) for src in (first, second)]
        if not all(matches):
            continue
        a, b = matches
        if a[0] != b[0] or abs(a[1] - b[1]) > 360 or abs(a[2] - b[2]) > 420:
            continue
        old, actual = SPOKEN[token], SPOKEN[a[0]]
        if UNIT_GROUPS[old][0] == UNIT_GROUPS[actual][0]:
            continue
        findings.append(
            {
                "char_start": tokens[i].start(),
                "char_end": tokens[i].end(),
                "observed": token,
                "spoken": a[0],
                "symbol": actual,
                "old_symbol": old,
                "start_ms": min(a[1], b[1]),
                "end_ms": max(a[2], b[2]),
                "acoustic_tokens": [list(a), list(b)],
            }
        )
    return findings


def scalar_context(source, word_ms, symbol):
    seq = window(source, word_ms - 23000, word_ms)
    found = []
    for i, (t, _, e) in enumerate(seq):
        if SPOKEN.get(t) != symbol or i < 4:
            continue
        if i + 1 < len(seq) and seq[i + 1][0] in COMPOUND:
            continue
        prev = [v[0] for v in seq[max(0, i - 12) : i]]
        if prev[-3:] != ["has", "units", "of"] or set(prev) & RISK:
            continue
        k = i - 4
        if seq[k][0] in ("which", "that"):
            k -= 1
        if k < 0:
            continue
        label = seq[k][0]
        if len(label) < 4 or label in GENERIC or not label.isalpha():
            continue
        found.append((label, seq[k][1], e))
    return found


def quantity_witness(first, second, when, symbol):
    a = scalar_context(first, when, symbol)
    b = scalar_context(second, when, symbol)
    found = [
        (la, min(sa, sb), max(ea, eb))
        for la, sa, ea in a
        for lb, sb, eb in b
        if la == lb and abs(sa - sb) <= 360 and abs(ea - eb) <= 420
    ]
    return found[0] if len(found) == 1 else None


def multiply_support(source, when, symbol):
    seq = window(source, when - 17500, when + 20)
    tokens = [w for w, *_ in seq]
    if set(tokens) & RISK:
        return False
    for i in range(2, len(tokens) - 7):
        if (
            tokens[i - 2 : i] != ["units", "of"]
            or SPOKEN.get(tokens[i]) != symbol
            or tokens[i + 1] != "per"
        ):
            continue
        denominator = SPOKEN.get(tokens[i + 2])
        if not denominator or denominator == symbol:
            continue
        for j in range(i + 5, len(tokens) - 3):
            if tokens[j - 2 : j] != ["units", "of"] or SPOKEN.get(tokens[j]) != denominator:
                continue
            tail = tokens[j + 1 :]
            if "multiply" not in tail or "cancel" not in tail:
                continue
            if tail.index("multiply") < tail.index("cancel") and any(
                SPOKEN.get(w) == denominator
                for w in tail[tail.index("multiply") + 1 : tail.index("cancel")]
            ):
                return True
    return False


def similar_label(a, b):
    if a == b:
        return True
    if min(len(a), len(b)) < 5:
        return False
    edits = sum(
        max(x2 - x1, y2 - y1)
        for kind, x1, x2, y1, y2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        if kind != "equal"
    )
    return edits <= 1


def board_units(lines, label):
    found = []
    for line in lines:
        match = re.fullmatch(r"\s*([A-Za-z]+)\s*[-–—:=→]?\s*\[\s*([A-Za-z]+)\s*\]\s*", line)
        if match and similar_label(match[1].lower(), label):
            found.append((match[2], line))
    return found


def board_label(lines, label, expected):
    found = board_units(lines, label)
    if not found or {v[0] for v in found} != {expected}:
        return None
    return [v[1] for v in found]
