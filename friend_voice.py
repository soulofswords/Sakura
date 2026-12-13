"""Read the Friend-mode performance tags the model writes.

Friend mode asks for one tag per spoken sentence: [register_emotion]"the words". The tag drives
voice speed/pitch preset and the avatar expression through companion_performance; it must never be
spoken or shown. Models that do not tag still work: the text passes through unchanged and the old
reply-emotion heuristic stays in charge.
"""
from __future__ import annotations

import re

TAG = re.compile(r"\[([a-zA-Z]+(?:_[a-zA-Z]+)+)\]\s*")
QUOTE = re.compile(r"[\u201c\"]([^\u201d\"]*)[\u201d\"]")


def _valid_keys():
    try:
        from companion_studio_settings import EMOTIONS

        return set(EMOTIONS)
    except Exception:
        return set()


def _looks_like_key(value: str) -> bool:
    keys = _valid_keys()
    return value in keys if keys else bool(re.fullmatch(r"[a-z]+_[a-z_]+", value))


def parse_tagged_reply(text: str):
    """(clean spoken text, performance keys in order). Unknown tags are dropped, never spoken."""
    if not isinstance(text, str) or "[" not in text:
        return text, []
    keys, parts = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        matches = list(TAG.finditer(line))
        if not matches:
            parts.append(line)
            continue
        for index, match in enumerate(matches):
            key = match.group(1).lower()
            if _looks_like_key(key):
                keys.append(key)
            start = match.end()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(line)
            chunk = line[start:end].strip()
            quoted = QUOTE.search(chunk)
            parts.append((quoted.group(1) if quoted else chunk).strip())
    clean = " ".join(part for part in parts if part)
    clean = re.sub(r"\s+", " ", clean).strip()
    if len(clean) > 1 and clean[0] in "\u201c\"" and clean[-1] in "\u201d\"":
        clean = clean[1:-1].strip()
    return clean, keys


def first_key(text: str):
    _, keys = parse_tagged_reply(text)
    return keys[0] if keys else None
