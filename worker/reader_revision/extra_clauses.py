"""Recover eligible caption clauses on corroborating speech clocks."""

import re
from bisect import bisect_left

from .chains import OP, OPS, RES, STRUCT, numeric
from .numeric_revisions import norm


class Voice:
    def __init__(self, words):
        self.words = words
        self.times = [w[1] for w in words]

    def exact(self, text, start, end):
        seq = norm(text)
        lo = max(0, bisect_left(self.times, start - 2500) - 1)
        hi = bisect_left(self.times, end + 2500)
        tokens = []
        ix = []
        for i in range(lo, hi):
            entries = norm(self.words[i][0])
            tokens.extend(entries)
            ix.extend([i] * len(entries))
        if not seq:
            return
        found = [k for k in range(len(tokens) - len(seq) + 1) if tokens[k : k + len(seq)] == seq]
        if len(found) != 1:
            return
        a = ix[found[0]]
        b = ix[found[0] + len(seq) - 1]
        if abs(self.words[a][1] - start) > 3400 or abs(self.words[b][2] - end) > 2900:
            return
        return a, b, self.words[a][1], self.words[b][2]


def supplement(cues, aligned, units, one, two):
    a, b = Voice(one), Voice(two)
    offers = []
    if len(cues) != len(aligned):
        raise ValueError("Caption and source cue counts differ")
    for i in range(len(cues)):
        for j in range(i, min(len(cues), i + 3)):
            if j > i and (
                cues[j]["start_ms"] - cues[j - 1]["end_ms"] > 1400
                or re.search(r"[.!?]\s*$", cues[j - 1]["text"])
            ):
                break
            if not re.search(r"[.!?]\s*$", cues[j]["text"]):
                continue
            raw = " ".join(v["text"] for v in cues[i : j + 1])
            if raw.endswith("?") or len(norm(raw)) < 6 or len(norm(raw)) > 49:
                continue
            command = OP.search(raw) and STRUCT.search(raw) and numeric(raw)
            if not (RES.search(raw) and (OPS.search(raw) or numeric(raw) >= 2) or command):
                continue
            text = re.sub(
                r"^(?:to the fact that|that|this says that|it would say that)\s+",
                "",
                raw,
                flags=re.I,
            )
            if not (raw[0].isupper() or text != raw or command and OP.match(raw)):
                continue
            start, end = aligned[i]["start_ms"], aligned[j]["end_ms"]
            if any(q["status"] == "retimed" for q in aligned[i : j + 1]):
                continue
            audio_text = text
            # A spoken compact index does not certify caption punctuation. Only two single digits
            # can be compared as one audible token; the displayed quote keeps that token opaque.
            if "indexseparator" in norm(text):
                if re.search(r"(?:sub\s+|_\s*\()\s*(?:\d{2,}\s*,|\d+\s*,\s*\d{2,})", text, re.I):
                    continue
                audio_text = re.sub(
                    r"([a-z])\s*_\s*\(\s*(\d)\s*,\s*(\d)\s*\)", r"\1 sub \2\3", text, flags=re.I
                )
                audio_text = re.sub(
                    r"([a-z])\s+sub\s+(\d)\s*,\s*(\d)", r"\1 sub \2\3", audio_text, flags=re.I
                )
            first = a.exact(audio_text, start, end)
            if not first:
                continue
            second = b.exact(audio_text, start, end)
            if second and max(abs(first[k] - second[k]) for k in (2, 3)) > 1700:
                second = None
            local = False
            if not second:
                for record in aligned[i : j + 1]:
                    local_asr = record.get("local_asr", {})
                    if "text" not in local_asr or not (
                        local_asr.get("start_ms", 10**10) <= first[2]
                        and local_asr.get("end_ms", -1) >= first[3]
                    ):
                        continue
                    want = " " + " ".join(norm(audio_text)) + " "
                    decoded = " " + " ".join(norm(local_asr["text"])) + " "
                    if want in decoded:
                        local = True
                        break
            aligned_command = (
                command and i == j and aligned[i]["status"] == "supported" and OP.match(raw)
            )
            if not (second or local or aligned_command):
                continue
            lo, hi, s, e = first
            u = dict(
                text=text,
                start_ms=s,
                end_ms=e,
                word_first=lo,
                word_last=hi,
                origin="subtitle",
                proof="acoustically_aligned_whole_command"
                if aligned_command and not (second or local)
                else "authored_clause_in_two_original_aac_decodes",
                official_start=i + 1,
                official_end=j + 1,
            )
            if audio_text != text:
                u.update(
                    text=" ".join(norm(audio_text)) + ".",
                    origin="asr",
                    proof="same_ordered_words_in_two_aac_decodes; compact index tokens unparsed",
                    author_notation=text,
                )
            if not any(
                v["start_ms"] < e
                and s < v["end_ms"]
                and len(set(norm(v["text"])) & set(norm(text))) / max(len(set(norm(text))), 1)
                > 0.82
                for v in units + offers
            ):
                offers.append(u)
    return offers
