"""Shared speech token and sentence boundaries."""

import re

TOKEN = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?|\d+(?:\.\d+)?")

BREAK = re.compile(r"""[.!?]["”']*(?=\s|$)""")

NUMBER = re.compile(r"\d|[=±≈≤≥×÷]|\b(?:half|quarter|twice|percent|double|triple|one over)\b", re.I)

RELATION = re.compile(
    r"\b(?:if|when|only|unless|without|except|given|rather than|instead|"
    r"while|whereas|different|opposite|same|relative|compared?|exceeds?|"
    r"at least|at most|must|cannot|does not|do not|depends?|regardless|"
    r"either)\b",
    re.I,
)

REASON = re.compile(
    r"\b(?:because|therefore|thus|hence|so that|as a result|in other "
    r"words|this means|allows?|results? in|causes?|leads? to|requires?|"
    r"as long as|according to)\b",
    re.I,
)

DEFINITION = re.compile(
    r"\b(?:is called|are called|is defined|is known|stands for|"
    r"represents?|denotes?|corresponds? to|is equal|equals?|is the|are "
    r"the|by definition|is a|is an|are examples? of)\b",
    re.I,
)

ACTION = re.compile(
    r"\b(?:add|subtract|divide|multiply|draw|measure|remove|identify|"
    r"choose|compare|label|calculate|determine|list|evaluate|assume|"
    r"select|verify|compute|estimate|design|describe|explain|test|"
    r"observe|consider|count|record|first|second|finally|last step|next "
    r"step|iterate|start by|start with|repeat|review|check|decide|"
    r"combine)\b",
    re.I,
)

PREFIX = re.compile(
    r"^(?:(?:as you can see|as we can see|as you might expect|as you "
    r"may recall|for example|in other words|as a result|remember that|"
    r"notice that|recall that|you can see that|we can see that|we find "
    r"that|let's see how|interestingly|fortunately|of course|in fact|"
    r"now|so|thus|hence)[,:]?\s+)+",
    re.I,
)


def sentence_slices(text):
    start = 0
    for m in BREAK.finditer(text):
        end = m.end()
        if re.search(
            r"\b(?:Mr|Mrs|Ms|Dr|Prof|vs|e\.g|i\.e|U\.S)\.$", text[max(0, end - 12) : end], re.I
        ):
            continue
        yield start, end
        start = end
    if text[start:].strip():
        yield start, len(text)
