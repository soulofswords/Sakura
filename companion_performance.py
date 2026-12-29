"""Bounded sentence-performance metadata shared by voice synthesis and avatar playback.

This supplies timing and voice mappings for local synthesis.
"""

import re

from companion_studio_settings import mood_name, settings, visual_mood


DELIVERY = {
    "happy": (7, 0.14),
    "amused": (9, 0.13),
    "surprised": (6, 0.20),
    "concerned": (-8, 0.26),
    "focused": (-4, 0.21),
}
SENTENCE_BREAK = re.compile(
    r"(?<!\b[A-Z]\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bDr\.)(?<!\bMrs\.)"
    r"(?<=[.!?…。！？।])\s+|(?<=[。！？।])(?=[^\s。！？।])"
)


def split_first_sentence(text):
    """Start at a sentence or a natural clause break. Never split arbitrary words."""
    stripped = text.strip()
    # Keep short interjections with the next sentence, without accidentally
    # forcing synthesis of the whole remaining paragraph ("Oh! ...").
    boundary = next((m for m in SENTENCE_BREAK.finditer(stripped) if m.start() >= 4), None)
    parts = [stripped[:boundary.start()], stripped[boundary.end():]] if boundary else [stripped]
    if len(parts[0]) > 36:
        # Favor a normal breath after a complete phrase, including greetings.
        for pause in re.finditer(r"(?<=[,;:])\s+(?!(?:Sir|Ma'am|Madam)\b)|\s+(?=[—–])|(?<=\w)(?=—\w)|(?<=[、，；])", parts[0], re.I):
            if 12 <= pause.start() <= 45:
                return stripped[:pause.start()], stripped[pause.end():]
    if len(parts[0]) > 68:
        # A run-on sentence may have no punctuation. Prefer a complete opening
        # phrase and leave the conjunction with its following clause.
        for pause in re.finditer(r"\s+(?=(?:because|but|so that|while|although|before|after|which|and then)\b)", parts[0], re.I):
            if 20 <= pause.start() <= 54 and len(parts[0][pause.end():].split()) >= 4:
                return stripped[:pause.start()], stripped[pause.end():]
    if len(parts) == 2 and len(parts[0]) >= 4 and parts[1].strip():
        return parts[0], parts[1]
    return text, None


def speech_phrases(text, rate, pause):
    phrases = SENTENCE_BREAK.split(text.strip(), maxsplit=7)
    delivery = []
    for index, phrase in enumerate(phrases):
        emphasis = 4 if phrase.endswith(("!", "！")) else -4 if phrase.endswith(("?", "？")) else 0
        gap = pause if index + 1 < len(phrases) else 0
        delivery.append((phrase, max(-40, min(40, rate + emphasis)), gap))
    return delivery


def sentence_performance(text, requested=None):
    config = settings().read()
    if not config["performance"]:
        return None
    if requested is not None:
        emotion = mood_name(requested)
    else:
        from companion_emotions import reply_emotion

        mood = reply_emotion("", text)
        emotion = {
            "happy": "casual_happy",
            "amused": "casual_laughing",
            "concerned": "casual_caring",
            "surprised": "casual_surprise",
            "focused": "serious_neutral",
            "curious": "casual_neutral",
        }.get(mood, "casual_neutral")
    voice = config["voice_map"].get(emotion, {})
    mood = "focused" if emotion == "serious_neutral" else visual_mood(emotion)
    rate, pause = DELIVERY.get(mood, (0, 0.17))
    return {
        "key": emotion,
        "emotion": mood,
        "pause": voice.get("pause", pause),
        "rate": voice.get("rate", rate),
        "voice": voice.get("voice", ""),
        "voice_capability": "voice selection, pacing and pauses; emotional acting depends on the voice engine",
    }
