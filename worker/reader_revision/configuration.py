"""Conservative timed relation extraction from two local acoustic decodes.

Only pair explicitly contrasted components. The first must also occur in an
inventory of the model currently being demonstrated. No domain nouns are listed.
"""

import re
import unicodedata
from bisect import bisect_left, bisect_right

HAN = r"[\u3400-\u9fff]"
WORD = r"[^\W\d_]+(?:[-'][^\W\d_]+)*"
CONTENT = (
    rf"(?!(?:a|an|the|our|its|this|that|we|had|and|or|if|is|was|from|with|on|in|by|to)\b){WORD}"
)
NOUN = rf"{CONTENT}(?: {CONTENT}){{0,2}}?"
ROLE = r"(?:model|replica|mockup|mock-up|prototype|reconstruction)"
SPEC = [
    dict(
        lang="en",
        representation=(
            rf"\b(?P<role>{ROLE}) (?:of|represents|depicts|reproduces|is based on) (?:the |"
            r"a |an |our )?(?P<subject>[\w-]+)"
        ),
        demonstration=rf"\bthis (?P<role>{ROLE})\b",
        positive=(
            r"(?:^| )(?:has got|has|contains|includes|consists of|is made up of|is got|"
            r"got) (?:the |a |an |these |its |two |only |just )?"
        ),
        inventory=r"\b(?:and|also|plus|along with|as well as)\b",
        hypothetical=(
            r"\b(?:will|would|could|might|may|can|should|hope|suppose|wish|want|plan|"
            r"propose|future|tomorrow|yesterday|if|not|never|neither|without|perhaps|"
            r"maybe|didn't|doesn't|isn't|wasn't|had)\b"
        ),
        ambiguous=(
            r"\b(?:other|another|different|second|former|previous|left|right|new|next|"
            r"modified|future|proposed) (?:version|model|replica|prototype|mockup|"
            r"reconstruction)\b|\b(?:i|we) (?:wonder|doubt|don't know|didn't know|can't "
            r"tell|cannot determine|couldn't tell)\b|\b(?:whether|back then|yesterday|"
            r"tomorrow|next time|in the future)\b"
        ),
        qualifier=(
            r"\b(?:extra|second|spare|another|more|additional|replacement|remaining|"
            r"missing|no|other|different|it|that|one|pair|either|new|old|own|our|their|"
            r"larger|smaller|longer|shorter|bigger|better|higher|lower|only|same|both|"
            r"modified|working|functioning)\b"
        ),
    ),
    dict(
        lang="zh",
        pair=(
            r"(?:在|作用于|作用在|来自)(?P<keep>[\u3400-\u9fff]{1,7}?)(?:上)?(?:或者|或|"
            r"以及|和)(?:在)?(?P<omit>[\u3400-\u9fff]{1,7}?)(?:上)?(?:如果|假如|"
            r"假设)(?:我们)?(?:在)?这(?:个|台|一)?(?P<role>模型|样机|复制品)(?:上|中|"
            r"里)(?:装有|装了|装上了|有)(?:一个|一块|一片|一根)?(?P=omit)"
        ),
        representation=(
            r"(?P<subject>[\u3400-\u9fff]{1,12}?)的(?:缩尺|实体|实物)?(?P<role>模型|样机|"
            r"复制品)"
        ),
        demonstration=r"这(?:个|台|一)?(?P<role>模型|样机|复制品)",
        positive=r"(?:具有|包括|包含|装有|装着|配有|保留了|由|有)",
        inventory=r"(?:以及|还有|和|与|并)",
        hypothetical=r"(?:未来|将要|计划|准备|如果|假如|或许|可能|没有|不含|不包括|也许|本想|将来)",
        ambiguous=(
            r"(?:另一个模型|第二个模型|其他模型|昨天|明天|未来|将来|不确定|不能确定|"
            r"不知道|是否|听说)"
        ),
        qualifier=(
            r"(?:备用|另|第二|额外|新|曾经|一对|更|不同|同样|更多|其余|较大|较小|大型|"
            r"小型)"
        ),
    ),
]


class Axis:
    def __init__(self, rows):
        self.parts = []
        self.starts = []
        self.ends = []
        self.spans = []
        cursor = 0
        prev_han = False
        for value, start, end, *_ in rows:
            raw = unicodedata.normalize("NFKC", value).casefold().replace("’", "'")
            for word in re.findall(
                r"[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+(?:[-'][^\W_\u3400-\u9fff]+)*", raw
            ):
                han = bool(re.fullmatch(HAN, word))
                if self.parts and not (han and prev_han):
                    self.parts.append(" ")
                    cursor += 1
                self.starts.append(cursor)
                self.parts.append(word)
                cursor += len(word)
                self.ends.append(cursor)
                self.spans.append((start, end))
                prev_han = han
        self.text = "".join(self.parts)

    def excerpt(self, start, end):
        first = bisect_right(self.ends, start)
        last = bisect_left(self.starts, end) - 1
        spans = self.spans[first : last + 1]
        if not spans or any(b[0] - a[1] > 1600 for a, b in zip(spans, spans[1:], strict=False)):
            return None
        return {
            "start_ms": spans[0][0],
            "end_ms": spans[-1][1],
            "text": self.text[self.starts[first] : self.ends[last]],
        }


def match_noun(text, name, lang):
    pattern = re.escape(name)
    if lang == "en":
        pattern = r"\b" + pattern + r"\b"
    return re.search(pattern, text)


def contradicted(text, noun, lang):
    n = re.escape(noun)
    if lang == "zh":
        return re.search(
            rf"(?:其实|实际上|确实|已经)(?:是)?(?:有|装有|配有|安装了)(?:一个)?{n}", text
        )
    return re.search(
        r"\b(?:actually|already|indeed|in fact|really) (?:we |it |this \w+ )?(?:do |does "
        rf")?(?:has|have|includes|contains|is equipped with) (?:a |an |the )?{n}\b|\b(?:it|"
        rf"this \w+) (?:has|includes|contains) (?:a |an |the ){n}\b|\b(?:actually|in fact|"
        rf"which) (?:we do|it does)\b|\b(?:the|its|our) {n} (?:is|was) (?:actually |"
        r"already |indeed )?(?:in place|installed|present|visible|fitted to this)\b|"
        r"\b(?:original|originals|full-sized? \w+|full-scale \w+|real \w+) (?:also "
        rf")?(?:lacks|lacked|never had|has no|omits|does not have) (?:a |an |the )?{n}\b",
        text,
    )


ART = r"(?:the |a |an |its )"
REF = rf"(?:this|our|the present|the current|the demonstrated|the) (?P<role>{ROLE})"
# Unpunctuated speech can end one clause immediately before a fresh NP + verb.
CLAUSE = (
    rf"(?:the|a|an|this|our|these|those) {NOUN} (?:was|were|is|are|had|has|have|does|do|"
    r"needs|uses|carries|includes|contains)\b"
)
BOUND = (
    r"(?= (?:and|but|although|while|whereas|or|because|so|when|which|therefore|unlike|"
    rf"however|now|the current|this|it|we|the prototype|the model|the replica)\b| {CLAUSE}|"
    r"$)"
)
OMISSIONS = [
    (
        "direct",
        rf"{REF} (?:currently |explicitly )?(?:lacks|omits|excludes|does not (?:have|"
        r"include|contain|use)|is built without|is shown without|has no) "
        rf"(?:{ART})?(?P<omit>{NOUN}){BOUND}",
    ),
    (
        "direct",
        rf"{ART}(?P<omit>{NOUN}) (?:is|was) (?:missing|absent|omitted|excluded|left out|"
        rf"left off|removed) (?:from|on|of) {REF}\b",
    ),
    (
        "direct",
        rf"{ART}(?P<omit>{NOUN}) (?:is|was) (?:left off|left out of|not installed on|not "
        rf"fitted to) {REF}\b",
    ),
    (
        "direct",
        rf"(?:we (?:omitted|excluded|removed)|there is no) (?:{ART})?(?P<omit>{NOUN}) "
        rf"(?:from|on|in) {REF}\b",
    ),
    (
        "conditional",
        r"(?:if (?:we|you|one) had|were (?:we|you) to (?:install|fit|mount|attach|add)) "
        rf"{ART}(?P<omit>{NOUN}) (?:mounted |installed |fitted )?(?:on|in|to) {REF}\b",
    ),
    (
        "conditional",
        rf"(?:if|suppose|assuming) {ART}(?P<omit>{NOUN}) (?:were|were to be) (?:mounted|"
        rf"installed|attached|fitted|present) (?:on|in|to) {REF}\b",
    ),
]
INVENTORY = re.compile(
    rf"\b{REF}\b(?P<prefix>(?: (?:here|that|you|you're|youre|are|seeing|see|can|now|shown|"
    rf"currently|presently|in|front|of|us|actually|only|just)){{0,9}}) "
    r"(?P<verb>is equipped with|is made up of|is built with|includes|contains|retains|"
    r"uses|incorporates|consists of|has got|has|is got|got|is at|is the)\b"
)
ALTERNATIVES = re.compile(
    rf"\b(?:the |either the |either )(?P<a>{NOUN}) (?:or|and|as well as) (?:on |at |in |"
    rf"from )?(?:the |a |an )(?P<b>{NOUN})(?= (?:if|only|when|provided|were|would|can|"
    r"could|might|may|will|is|are|depending|during)\b|$)"
)
NP = re.compile(
    rf"^(?:(?:only|just) )?(?:(?:{ART})|(?:one |two ))?(?P<component>{NOUN})(?= (?:and|"
    r"with|plus|along with|as well as|but|while|whereas|this|our|the model|the replica|it|"
    r"there)\b|$)"
)
NEG = re.compile(
    r"\b(?:may|might|could|would|will|shall|should|planning|plan|planned|proposed|"
    r"possibly|perhaps|suppose|assuming|imagine|unsure|maybe|whether|wish|wishful|if|"
    r"doubt|suspect|denied|deny|not true|not sure|not clear|not know|don't know|do not "
    r"know|isn't clear|didn't check)\b"
)


def english(axis):
    """Compose reference, present inventory and absence as separate propositions."""
    spec = SPEC[0]
    text = axis.text
    proposals = []
    refs = list(re.finditer(spec["representation"], text))
    inventories = list(INVENTORY.finditer(text))
    for mode, pattern in OMISSIONS:
        for om in re.finditer(r"\b" + pattern, text):
            role, missing = om["role"], om["omit"]
            preceding = text[max(0, om.start() - 82) : om.start()]
            following = text[om.end() : om.end() + 110]
            if (
                re.search(spec["qualifier"], missing)
                or re.search(
                    r"\b(?:if|and|or|on|of|from|to|as|have|does|more|will|than|what|how)\b", missing
                )
                or re.search(spec["ambiguous"], preceding + " " + following[:70])
                or re.search(
                    r"\b(?:not true that|do not know (?:whether|if)|wonder (?:whether|if)|"
                    r"will say|might say|once|used to|pretend that)\s*$",
                    preceding,
                )
            ):
                continue
            if mode == "direct" and (
                NEG.search(" ".join(preceding.split()[-4:]))
                or re.match(
                    r" (?:only|until|next|in a future|if|when|in the future|after)", following
                )
            ):
                continue
            if re.search(
                r"\b(?:tomorrow|yesterday|we will (?:fit|add|install)|we plan to|next "
                r"time|later on|instead of the present|previously|back then|last year|"
                r"last week|in those days)\b",
                following[:75],
            ):
                continue
            for inv in inventories:
                if inv["role"] != role:
                    continue
                between = text[min(om.end(), inv.end()) : max(om.start(), inv.start())]
                if re.search(spec["ambiguous"], between) or contradicted(
                    text[min(inv.start(), om.start()) : max(inv.end(), om.end()) + 130],
                    missing,
                    "en",
                ):
                    continue
                if NEG.search(" ".join(text[max(0, inv.start() - 65) : inv.start()].split()[-3:])):
                    continue
                intro = [
                    m for m in refs if m["role"] == role and m.end() <= min(inv.start(), om.start())
                ]
                if not intro:
                    continue
                ref = intro[-1]
                # Keep an immediately spoken correction attached to the referent.
                corrected = re.match(
                    r" (?:actually |in fact )?(?:it's |it is |this is )?not (?:exactly |"
                    r"quite )?(?:the |a |an )?" + re.escape(ref["subject"]) + r"\b",
                    text[ref.end() :],
                )
                r = axis.excerpt(ref.start(), ref.end() + (corrected.end() if corrected else 0))
                if not r:
                    continue
                tail = text[inv.end() : inv.end() + 145].strip()
                tail = re.split(
                    r"\b(?:this|our|the current|the present|the demonstrated|the) "
                    + ROLE
                    + (
                        r"\b|\b(?:they|these|because|so that|which is|are used|is used|we "
                        r"will|we want|if|there is no)\b|\b"
                    )
                    + CLAUSE,
                    tail,
                )[0].strip()
                if match_noun(tail, missing, "en"):
                    continue
                leading = NP.search(tail)
                closed = bool(
                    re.match(r"(?:only|just) ", tail)
                    or re.search(r"\b(?:only|just)$", inv["prefix"])
                )
                alternatives = []
                # Coordinate lists and hypothetical clauses have independent syntax.
                # Restrict joint proof to one contiguous, short utterance.
                a_start = max(0, om.start() - 120)
                for alt in ALTERNATIVES.finditer(text[a_start : om.start()].strip()):
                    names = [alt["a"], alt["b"]]
                    if missing in names and names[0] != names[1]:
                        other = names[1 - names.index(missing)]
                        if match_noun(tail, other, "en"):
                            proposed_start = text.rfind("the " + names[0], a_start, om.start())
                            if proposed_start >= 0:
                                alternatives.append((other, proposed_start))
                if alternatives:
                    other, proof_start = alternatives[-1]
                elif leading and (mode == "direct" or closed):
                    other = leading["component"]
                    proof_start = om.start()
                else:
                    continue
                if not other or other == missing or re.search(spec["qualifier"], other):
                    continue
                named = match_noun(text[inv.end() : inv.end() + 145], other, "en")
                if not named:
                    continue
                v = axis.excerpt(inv.start(), inv.end() + named.end())
                c = axis.excerpt(proof_start, om.end())
                if not v or not c:
                    continue
                if (
                    max(v["end_ms"], c["end_ms"]) - r["start_ms"] > 75000
                    or abs(v["end_ms"] - c["end_ms"]) > 45000
                    or c["end_ms"] - c["start_ms"] > 12000
                ):
                    continue
                if any(
                    m["subject"] != ref["subject"]
                    for m in intro[:-1]
                    if (q := axis.excerpt(*m.span())) and r["start_ms"] - q["start_ms"] < 45000
                ):
                    continue
                proposals.append(
                    dict(
                        lang="en",
                        role=role,
                        keep=other,
                        omit=missing,
                        subject=ref["subject"],
                        strong_inventory=inv["verb"] not in ("is at", "is the"),
                        passages=[r, v, c],
                    )
                )
    # Two surface patterns can denote the identical utterance and physical claim.
    unique = {
        (
            p["subject"],
            p["role"],
            p["keep"],
            p["omit"],
            tuple((v["start_ms"], v["end_ms"]) for v in p["passages"]),
        ): p
        for p in proposals
    }
    return list(unique.values())


def analyze(axis):
    proposals = english(axis)
    for spec in SPEC[1:]:
        lang = spec["lang"]
        for match in re.finditer(spec["pair"], axis.text):
            keep, omit, role = (match[k] for k in ("keep", "omit", "role"))
            if (
                keep == omit
                or re.search(spec["qualifier"], omit)
                or re.search(spec["qualifier"], keep)
            ):
                continue
            pair = axis.excerpt(*match.span())
            if not pair:
                continue
            prior = axis.text[: match.start()]
            inventories = [
                m for m in re.finditer(spec["demonstration"], prior) if m["role"] == role
            ]
            if not inventories:
                continue
            demo = inventories[-1]
            # Compact presentation of inventory: cut *after* the first conjunction
            # following the retained component, so subsequent discussion is separate.
            stay = prior[demo.end() : demo.end() + 160]
            kn = match_noun(stay, keep, lang)
            if not kn:
                continue
            connective = re.search(spec["inventory"], stay[kn.end() : kn.end() + 16])
            if not connective or connective.start() > 3:
                continue
            inv_end = demo.end() + kn.end() + connective.end()
            inventory = axis.excerpt(demo.start(), inv_end)
            head = stay[: kn.start()]
            if (
                not inventory
                or re.search(spec["hypothetical"], head)
                or match_noun(head, omit, lang)
            ):
                continue
            # Reject a listed omitted component anywhere in the literal inventory.
            rest = stay[kn.end() : kn.end() + 75]
            rest = re.split(
                r"\b(?:these|they|which|that is|because|so that|are used|this is)\b|"
                r"(?:它们|这些|用来|因为)",
                rest,
            )[0]
            if match_noun(rest, omit, lang):
                continue
            strong = bool(re.search(spec["positive"], head))
            # Weak syntax may corroborate nouns, never alone establishes presence.
            if not strong and not (
                lang == "en" and re.search(r"\b(?:is at|is the|is a|is an)\b", head)
            ):
                continue
            refs = [
                m
                for m in re.finditer(spec["representation"], prior[: demo.start()])
                if m["role"] == role
            ]
            if not refs:
                continue
            ref = refs[-1]
            representation = axis.excerpt(*ref.span())
            if not representation or not (
                0 <= pair["start_ms"] - representation["end_ms"] <= 75000
                and 0 <= pair["start_ms"] - inventory["end_ms"] <= 45000
            ):
                continue
            if (
                re.search(spec["ambiguous"], axis.text[ref.end() : match.end() + 65])
                or contradicted(axis.text[demo.start() : match.end() + 160], omit, lang)
                or re.search(
                    r"\b(?:would be added|were to add|when we add|will be fitted|we will "
                    r"add|we will install)\b|(?:待安装|下次安装|以后安装)",
                    axis.text[max(0, match.start() - 70) : match.end() + 90],
                )
            ):
                continue
            preceding_refs = [
                m
                for m in refs[:-1]
                if (old := axis.excerpt(*m.span()))
                and 0 <= representation["start_ms"] - old["start_ms"] < 45000
            ]
            if any(m["subject"] != ref["subject"] for m in preceding_refs):
                continue
            proposals.append(
                dict(
                    lang=lang,
                    role=role,
                    keep=keep,
                    omit=omit,
                    subject=ref["subject"],
                    strong_inventory=strong,
                    passages=[representation, inventory, pair],
                )
            )
    return proposals


def extract(first, second):
    left, right = analyze(Axis(first)), analyze(Axis(second))
    results = []
    for a in left:
        matches = [
            b
            for b in right
            if all(a[k] == b[k] for k in ("role", "keep", "omit", "subject", "lang"))
            and all(
                max(abs(p["start_ms"] - q["start_ms"]), abs(p["end_ms"] - q["end_ms"])) <= 650
                for p, q in zip(a["passages"], b["passages"], strict=False)
            )
            and (a["strong_inventory"] or b["strong_inventory"])
        ]
        if len(matches) == 1:
            results.append(dict(**a, other_decode=matches[0]["passages"]))
    return results
