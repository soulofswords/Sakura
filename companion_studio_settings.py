"""Private Companion performance settings; no weights, credentials or conversation transcripts."""

import copy
import hashlib
import json
import re
from pathlib import Path

from atomic_state import atomic_text, state_lock

REGISTERS = {
    "polite": "neutral smile happy caring sad worried cold angry embarrassed surprise fear",
    "casual": "neutral smile happy very_happy playful laughing relieved shy embarrassed mumbling jealous caring surprise angry frustrated sad tired fear worried",
    "serious": "neutral cold disappointed surprise angry very_angry protective worried anxious sad fear",
    "intimate": "neutral happy very_happy smile playful shy very_shy caring very_caring jealous mumbling relieved tearful sad very_sad sleepy tired worried",
    "whisper": "neutral happy smile caring relieved shy sad worried tearful sleepy",
}
EMOTIONS = tuple(
    f"{register}_{mood}"
    for register, moods in REGISTERS.items()
    for mood in moods.split()
)
PROMPTS = {
    "reaction": "Choose a brief listening reaction, not an answer. Return JSON with kind quiet, listening, warm or curious. Do not invent facts or promise actions.",
    "dialogue": "Stay with the actual conversation. Be warm, specific and concise, and use the supplied room and tool state. User corrections take priority. Do not invent offscreen activities.",
    "reflection": "Choose one conversational pacing category from these quoted turns. Return JSON with pace brief, supportive, curious or quiet. No private reasoning, user profiling, diagnoses, invented memories or commands.",
}
DEFAULT = {
    "version": 1,
    "performance": True,
    "helper": False,
    "banks_enabled": False,
    "roles": {
        "enabled": False,
        "reaction": "current",
        "dialogue": "current",
        "reflection": "current",
        "reflections": False,
    },
    "prompts": PROMPTS,
    "pronunciations": [],
    "voice_map": {},
    "banks": {},
    "routine": {
        "enabled": False,
        "morning": "",
        "afternoon": "",
        "evening": "",
        "night": "",
    },
}


def clean_text(value, maximum, *, empty=True):
    if (
        not isinstance(value, str)
        or len(value) > maximum
        or any(ord(c) < 32 and c not in "\n\t" for c in value)
    ):
        raise ValueError("Enter bounded plain text without control characters.")
    value = value.strip()
    if not empty and not value:
        raise ValueError("This value cannot be empty.")
    return value


def model_key(path):
    return hashlib.sha256(str(path).replace("\\", "/").encode("utf8")).hexdigest()[:24]


def mood_name(emotion):
    if emotion not in EMOTIONS:
        raise ValueError("Choose a supported emotion and speaking register.")
    return emotion


def visual_mood(emotion):
    mood = str(emotion).partition("_")[2]
    if mood in ("happy", "very_happy", "smile", "relieved"):
        return "happy"
    if mood in ("playful", "laughing", "shy", "very_shy", "embarrassed"):
        return "amused"
    if mood == "surprise":
        return "surprised"
    if mood in ("angry", "very_angry", "cold", "disappointed"):
        return "focused"
    if mood in (
        "caring",
        "very_caring",
        "sad",
        "very_sad",
        "tearful",
        "worried",
        "anxious",
        "fear",
    ):
        return "concerned"
    return "neutral"


class StudioSettings:
    def __init__(self, root):
        self.path = Path(root) / "companion-studio.json"

    def read(self):
        try:
            if self.path.stat().st_size > 250_000:
                return copy.deepcopy(DEFAULT)
            value = json.loads(self.path.read_text(encoding="utf8"))
            return self.validate(value)
        except (OSError, ValueError, TypeError):
            return copy.deepcopy(DEFAULT)

    @staticmethod
    def validate(value):
        if not isinstance(value, dict) or set(value) - set(DEFAULT):
            raise ValueError("Unknown Companion performance setting.")
        result = copy.deepcopy(DEFAULT)
        for field in ("performance", "helper", "banks_enabled"):
            if field in value:
                if type(value[field]) is not bool:
                    raise ValueError("Choose On or Off.")
                result[field] = value[field]
        for field in ("roles", "prompts", "routine"):
            item = value.get(field, {})
            if not isinstance(item, dict) or set(item) - set(DEFAULT[field]):
                raise ValueError("Unknown " + field + " setting.")
            result[field].update(item)
        for field in ("enabled", "reflections"):
            if type(result["roles"][field]) is not bool:
                raise ValueError("Choose whether model roles are enabled.")
        for role in ("reaction", "dialogue", "reflection"):
            result["roles"][role] = clean_text(result["roles"][role], 180, empty=False)
            result["prompts"][role] = clean_text(
                result["prompts"][role], 2400, empty=False
            )
        if type(result["routine"]["enabled"]) is not bool:
            raise ValueError("Choose whether virtual routines are enabled.")
        for slot in ("morning", "afternoon", "evening", "night"):
            result["routine"][slot] = clean_text(result["routine"][slot], 500)
        rows = value.get("pronunciations", [])
        if not isinstance(rows, list) or len(rows) > 50:
            raise ValueError("Keep at most 50 pronunciation rules.")
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or set(row) - {
                "written",
                "spoken",
                "language",
            }:
                raise ValueError("Invalid pronunciation rule.")
            written = clean_text(row.get("written"), 64, empty=False)
            spoken = clean_text(row.get("spoken"), 128, empty=False)
            language = row.get("language", "All")
            if (
                language not in ("All", "English", "Hindi", "Hinglish")
                or (written.casefold(), language) in seen
            ):
                raise ValueError(
                    "Choose a language and keep each pronunciation rule unique."
                )
            seen.add((written.casefold(), language))
            result["pronunciations"].append(
                {"written": written, "spoken": spoken, "language": language}
            )
        mapping = value.get("voice_map", {})
        if not isinstance(mapping, dict) or len(mapping) > len(EMOTIONS):
            raise ValueError("Invalid voice map.")
        from config import VOICE_PRESETS

        allowed = {p["id"] for p in VOICE_PRESETS if p.get("voice") != "rvc"}
        for emotion, row in mapping.items():
            mood_name(emotion)
            if not isinstance(row, dict) or set(row) - {"voice", "rate", "pause"}:
                raise ValueError("Invalid emotional voice settings.")
            voice = row.get("voice", "")
            rate, pause = row.get("rate", 0), row.get("pause", 0.1)
            if voice and voice not in allowed:
                raise ValueError("Choose an installed built-in voice.")
            if type(rate) not in (int, float) or not -20 <= rate <= 20:
                raise ValueError("Voice rate must be between -20 and 20 percent.")
            if type(pause) not in (int, float) or not 0 <= pause <= 1:
                raise ValueError("Pause must be between zero and one second.")
            result["voice_map"][emotion] = {
                "voice": voice,
                "rate": rate,
                "pause": pause,
            }
        banks = value.get("banks", {})
        if not isinstance(banks, dict) or len(banks) > 100:
            raise ValueError("Keep banks for at most 100 avatars.")
        for key, bank in banks.items():
            if (
                not isinstance(key, str)
                or not re.fullmatch("[a-f0-9]{24}", key)
                or not isinstance(bank, dict)
                or len(bank) > len(EMOTIONS)
            ):
                raise ValueError("Invalid avatar bank.")
            result["banks"][key] = {}
            for emotion, entries in bank.items():
                mood_name(emotion)
                if not isinstance(entries, list) or len(entries) > 12:
                    raise ValueError("Keep at most 12 choices per emotion.")
                choices = []
                for entry in entries:
                    if not isinstance(entry, dict) or set(entry) - {
                        "expression",
                        "motion",
                        "weight",
                    }:
                        raise ValueError("Invalid animation choice.")
                    choice = {
                        field: clean_text(entry.get(field, ""), 120)
                        for field in ("expression", "motion")
                    }
                    weight = entry.get("weight", 1)
                    if (
                        not any(choice.values())
                        or type(weight) not in (int, float)
                        or not 0 < weight <= 100
                    ):
                        raise ValueError(
                            "Choose an expression or motion and a weight from 1 to 100."
                        )
                    choices.append({**choice, "weight": weight})
                result["banks"][key][emotion] = choices
        return result

    def update(self, changes):
        if not isinstance(changes, dict):
            raise ValueError("Send a settings object.")
        with state_lock(self.path):
            current = self.read()
            for field, value in changes.items():
                if field in ("roles", "prompts", "routine") and isinstance(value, dict):
                    current[field].update(value)
                else:
                    current[field] = value
            result = self.validate(current)
            encoded = json.dumps(result, ensure_ascii=False)
            if len(encoded.encode("utf8")) > 250_000:
                raise ValueError(
                    "Companion settings are full. Remove unused avatar banks first."
                )
            atomic_text(self.path, encoded)
        return result

    def pronounce(self, text, language="All"):
        rows = [
            r
            for r in self.read()["pronunciations"]
            if r["language"] in ("All", language)
        ]
        # Prefer a language-specific rule, then the longest whole word/phrase. Never replace recursively.
        mapping = {
            r["written"].casefold(): r["spoken"]
            for r in sorted(rows, key=lambda r: r["language"] == language)
        }
        if not mapping:
            return text
        pattern = re.compile(
            r"(?<!\w)(?:"
            + "|".join(re.escape(key) for key in sorted(mapping, key=len, reverse=True))
            + r")(?!\w)",
            re.I,
        )
        return pattern.sub(lambda match: mapping[match[0].casefold()], text)


_settings = None


def settings():
    global _settings
    if _settings is None:
        from config import BASE_DIR

        _settings = StudioSettings(BASE_DIR / "desktop-profile")
    return _settings
