"""Decode authored WebVTT and preserve its original cue clock."""

import html
import re

TIME = r"(?:\d{2,}:)?[0-5]\d:[0-5]\d[.,]\d{3}"
TIMELINE = re.compile(rf"({TIME})\s+-->\s+({TIME})(?:\s+.*)?")
MARKUP = re.compile(r"</?(?:b|i|u|ruby|rt|c|v|lang|font)(?=[.\s>/])[^>]*>|<" + TIME + r">", re.I)
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")


def milliseconds(value):
    pieces = value.replace(",", ".").replace(".", ":").split(":")
    h, m, s, ms = [0] * (4 - len(pieces)) + [int(part) for part in pieces]
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def timed_cues(raw):
    blocks = re.split(r"\n[ \t]*\n", raw.replace("\r\n", "\n").replace("\r", "\n").strip())
    header = blocks.pop(0).splitlines()
    if (
        not header
        or not re.fullmatch(r"WEBVTT(?:[ \t].*)?", header[0])
        or any("-->" in line for line in header)
    ):
        raise ValueError("Invalid WEBVTT header")
    cues = []
    for block in blocks:
        lines = block.splitlines()
        if lines and (re.match(r"^NOTE(?:\s|$)", lines[0]) or lines[0] in {"STYLE", "REGION"}):
            continue
        line_index = next((i for i in (0, 1) if i < len(lines) and "-->" in lines[i]), None)
        match = TIMELINE.fullmatch(lines[line_index].strip()) if line_index is not None else None
        if not match:
            raise ValueError(f"Unrecognized timeline block {len(cues) + 1}")
        text = html.unescape(
            MARKUP.sub("", " ".join(s.strip() for s in lines[line_index + 1 :]))
        ).strip()
        cues.append(dict(start_ms=milliseconds(match[1]), end_ms=milliseconds(match[2]), text=text))
    if (
        not 0 < len(cues) <= 10000
        or any(
            not cue["text"].strip()
            or len(cue["text"]) > 65536
            or not 0 <= cue["start_ms"] < cue["end_ms"]
            for cue in cues
        )
        or any(c["start_ms"] < old["start_ms"] for c, old in zip(cues[1:], cues, strict=False))
    ):
        raise ValueError("Invalid subtitle cues")
    return cues
