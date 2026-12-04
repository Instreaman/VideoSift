"""Build exact numeric atoms from a limited English grammar with no approximate comparisons."""

import re
from fractions import Fraction

SMALL = dict(
    enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen".split()
    )
)
SMALL = {v: k for k, v in SMALL.items()}
TENS = {
    k: v
    for k, v in zip(
        "twenty thirty forty fifty sixty seventy eighty ninety".split(),
        range(20, 100, 10),
        strict=True,
    )
}
DENOMS = dict(
    zip(
        "half third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
        "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split(),
        range(2, 21),
        strict=True,
    )
)
DENOMS.update({"halves": 2, "quarter": 4, "quarters": 4, "hundredth": 100, "thousandth": 1000})
NUM = re.compile(r"[+-]?\d+(?:\.\d+)?(?:/\d+)?%?")


def small_number(words: list[str], start: int):
    if start >= len(words):
        return None
    w = words[start]
    if w in SMALL:
        return SMALL[w], start + 1
    if w in TENS:
        j = start + 1
        result = TENS[w]
        if j < len(words) and 0 < SMALL.get(words[j], -1) < 10:
            result += SMALL[words[j]]
            j += 1
        return result, j
    return None


def number(words: list[str], start: int):
    i = start
    negative = words[i] in ("negative", "minus", "−")
    if negative:
        i += 1
    if i >= len(words):
        return None
    w = words[i]
    percent = False
    if NUM.fullmatch(w):
        try:
            value = Fraction(w.rstrip("%"))
        except (ValueError, ZeroDivisionError):
            return None
        percent = w.endswith("%")
        i += 1
    elif first := small_number(words, i):
        value, i = first
        if i < len(words) and words[i] == "hundred":
            value *= 100
            i += 1
            j = i + 1 if i < len(words) and words[i] == "and" else i
            if rest := small_number(words, j):
                value += rest[0]
                i = rest[1]
        if i < len(words) and words[i] in {"thousand", "million"}:
            value *= {"thousand": 1000, "million": 1000000}[words[i]]
            i += 1
        if i < len(words) and words[i] == "point":
            digits = []
            j = i + 1
            while j < len(words) and 0 <= SMALL.get(words[j], -1) <= 9:
                digits.append(str(SMALL[words[j]]))
                j += 1
            if digits:
                value += Fraction(int("".join(digits)), 10 ** len(digits))
                i = j
        value = Fraction(value)
    else:
        return None
    if i < len(words):
        w = words[i]
        denominator = DENOMS.get(w) or DENOMS.get(w.removesuffix("s"))
        if denominator:
            value /= denominator
            i += 1
    if i < len(words) and words[i] in {"percent", "%"}:
        percent = True
        i += 1
    if negative:
        value = -value
    # The delimiters prevent a digit inside one atom from matching another quantity.
    suffix = "%" if percent else ""
    return f"#{value}{suffix}#", i


def atoms(words: list[str]) -> list[tuple[str, int, int]]:
    out = []
    i = 0
    while i < len(words):
        if parsed := number(words, i):
            atom, j = parsed
        else:
            atom, j = words[i], i + 1
        out.append((atom, i, j - 1))
        i = j
    return out
