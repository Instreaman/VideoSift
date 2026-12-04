"""Corroborate positive top-level fraction factors in two independent source crops."""

import re
from collections import defaultdict
from itertools import combinations

TOKEN = re.compile(r"\\[A-Za-z]+|\\.|[^\s]")
SIMPLE = r"(?:[A-Za-z0-9](?:[_^]\{[A-Za-z0-9]+\})?)+"
FRACTION = re.compile(r"\\frac\{(" + SIMPLE + r")\}\{(" + SIMPLE + r")\}")
ATOM = re.compile(r"([A-Za-z]|[0-9]+)(?:([_^])\{([A-Za-z0-9]+)\})?")


def math_ml(numerator, denominator):
    """Serialized MathML counted against the reader's display allowance."""

    def row(term):
        if not term or len(term) > 512 or not re.fullmatch(SIMPLE, term):
            raise ValueError("Invalid fraction factor")
        parts = []
        for base, operator, index in ATOM.findall(term):
            tag = "mn" if base.isdigit() else "mi"
            item = f"<{tag}>{base}</{tag}>"
            if operator:
                tag = "mn" if index.isdigit() else "mi"
                op = "msup" if operator == "^" else "msub"
                item = f"<{op}>{item}<{tag}>{index}</{tag}></{op}>"
            parts.append(item)
        return "<mrow>" + "".join(parts) + "</mrow>"

    return (
        '<math xmlns="http://www.w3.org/1998/Math/MathML"><mfrac>'
        + row(numerator)
        + row(denominator)
        + "</mfrac></math>"
    )


def factors(text):
    # Positive top-level multiplicative factors only. Decline relations, binomials,
    # radical/fraction nesting and fractions inside a signed or inverted expression.
    tokens = TOKEN.findall(text)
    depth = 0
    candidates = set()
    for i, token in enumerate(tokens):
        if depth == 0 and token in {"=", "+", "-", "/", "÷", "<", ">", r"\div", r"\over"}:
            return set()
        if depth == 0 and token in {r"\frac", r"\tfrac", r"\dfrac"}:
            # An explicit leading scalar or stand-alone fraction. Reject units,
            # function arguments, exponents and arbitrary enclosing operators.
            prefix = "".join(tokens[:i])
            if re.fullmatch(r"(?:[A-Za-z0-9](?:_\{[0-9]+\})?)*", prefix):
                remaining = r"\frac" + "".join(tokens[i + 1 :])
                candidate = FRACTION.match(remaining)
                if candidate and not remaining[candidate.end() :].startswith(("^", "_", "!")):
                    candidates.add(candidate.groups())
        if token == "{":
            depth += 1
        if token == "}":
            depth -= 1
            if depth < 0:
                return set()
    return candidates if depth == 0 else set()


def corroborate(attachments, pix, paddle):
    matches = defaultdict(list)
    for observation in attachments:
        digest = observation.get("model_input_sha256")
        if digest is None:
            continue
        if digest not in pix or digest not in paddle:
            raise ValueError("No matching frozen model predictions for regenerated board crop")
        for factor in factors(pix[digest]) & factors(paddle[digest]):
            matches[factor].append(observation)
    accepted = []
    for (num, den), supports in sorted(matches.items()):
        if any(
            abs(a["timestamp_us"] - b["timestamp_us"]) >= 30_000_000
            and a["crop_sha256"] != b["crop_sha256"]
            for a, b in combinations(supports, 2)
        ):
            accepted.append({"numerator": num, "denominator": den, "observations": supports})
    return accepted
