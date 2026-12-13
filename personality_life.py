"""Her own day, picked once per time slot with a date seed.

OpenAmika's daily-life layer, ported: five possible days per slot, one chosen for the whole slot,
so her afternoon does not change in the middle of a conversation. This is her fictional life. It is
not evidence about the user, not a memory fact and not a tool result, and it never reaches the fact
ledger. Failures return an empty string: a broken file must not break a conversation.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

SCENES = Path(__file__).resolve().parent / "personality" / "scenes.json"
SLOTS = (("morning", 5, 12), ("afternoon", 12, 17), ("evening", 17, 22), ("night", 22, 24))
_cache = {"mtime": None, "data": None}


def slot_for(hour: int) -> str:
    hour = int(hour) % 24
    if hour < 5:
        return "night"
    for name, start, end in SLOTS:
        if start <= hour < end:
            return name
    return "night"


def _load():
    try:
        mtime = SCENES.stat().st_mtime
        if _cache["mtime"] != mtime:
            _cache["data"] = json.loads(SCENES.read_text(encoding="utf-8"))
            _cache["mtime"] = mtime
        return _cache["data"]
    except (OSError, ValueError):
        return None


def index_for(date: datetime, slot: str, count: int) -> int:
    """Stable for one date and slot, different tomorrow, independent of the clock time."""
    if count <= 0:
        return 0
    seed = hashlib.sha256(f"{date.strftime('%Y-%m-%d')}|{slot}".encode()).digest()
    return int.from_bytes(seed[:4], "big") % count


def pick(date: datetime, slot: str) -> str:
    data = _load()
    if not isinstance(data, dict):
        return ""
    block = data.get("weekend" if date.weekday() >= 5 else "weekday", {})
    options = block.get(slot) if isinstance(block, dict) else None
    if not isinstance(options, list) or not options:
        return ""
    value = options[index_for(date, slot, len(options))]
    return value if isinstance(value, str) else ""


def daily_context(now: datetime | None = None, city: str = "") -> str:
    """One system line: the date, the slot, and what she did today. Empty when unavailable."""
    try:
        now = now or datetime.now().astimezone()
        text = pick(now, slot_for(now.hour))
        if not text:
            return ""
        if city:
            text = text.replace("{city}", city)
        else:
            text = text.replace("a part of {city}", "a part of the city").replace("{city}", "the city")
        weekday = now.strftime("%A")
        return (f"Your day, supplied by the app (fictional, yours, not a fact about him): today is {weekday}, "
                f"{now.strftime('%d %B')}, {slot_for(now.hour)}. {text} "
                f"Answer from this if it is relevant; do not contradict it, and do not invent different hours.")
    except Exception:
        return ""
