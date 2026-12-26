"""Extract emotion tags from model replies for Friend mode voice/avatar routing.

OpenAmika-style contract: the model emits [register_emotion]"text" tags that we parse
to drive TTS emotion mapping and avatar expression. Falls back to heuristic when
no tag is present.
"""

import re
from companion_studio_settings import EMOTIONS


# Parse [register_emotion]"quoted text" — one tag per sentence, never spoken
TAG_PATTERN = re.compile(r'\[([a-z_]+)]"([^"]+)"', re.I)


def extract_emotion_tag(reply_text):
    """Parse the first [register_emotion]"text" tag from a model reply.

    Returns the emotion tag (e.g., 'casual_shy') if found and valid, else None.
    The tag must be in the registered set of emotions.
    """
    if not reply_text:
        return None
    match = TAG_PATTERN.search(reply_text)
    if match:
        tag = match.group(1).lower()
        if tag in EMOTIONS:
            return tag
    return None


def strip_emotion_tags(text):
    """Remove all emotion tags from text, leaving clean spoken content.

    Handles the OpenAmika contract: [register_emotion]"text"
    Also handles legacy format: [tag](action)text -> text
    """
    if not text:
        return text
    # New quoted format: [tag]"text" -> text
    text = TAG_PATTERN.sub(r'\2', text)
    # Legacy parenthesized format: [tag](action)text -> text
    text = re.sub(r'\[([^\]]+)\]\([^\)]+\)', r'\1', text)
    # [QUIET] is a no-speech signal; keep it as a signal for the pipeline,
    # but strip other bare tags.
    text = re.sub(r'\[([^\]]+)\]', lambda m: m.group(0) if m.group(1).strip().upper() == 'QUIET' else '', text)
    return text


def reply_emotion(user_text, reply, exploring=False):
    """Determine the appropriate emotion for avatar expression.

    First tries to extract an explicit [register_emotion] tag from the reply.
    Falls back to heuristic pattern matching for emotion cues.

    Returns a visual mood string (e.g., 'shy', 'happy', 'neutral').
    """
    # First priority: explicit tag from model
    tagged = extract_emotion_tag(reply)
    if tagged:
        # visual_mood returns the mapped string (e.g., 'casual_shy' -> 'shy')
        return visual_mood(tagged)

    # Fallback: heuristic detection from reply content
    user = str(user_text or '')[:2000].lower()
    answer = str(reply or '')[:4000].lower()

    if re.search(r'\b(?:grieving|lonely|frustrated|heartbroken|panic|struggling|lost my job|passed away|pareshan|udaas|mood off|naukri chali gayi)\b|दुखी|परेशान|उदास|नौकरी चली गई', user) or \
       re.search(r'\b(?:sorry to hear|sounds (?:really )?(?:hard|painful)|that sounds difficult|i.m sorry|be careful|afsos|akele nahi)\b|अफसोस|अफ़सोस|अकेले नहीं', answer):
        return 'concerned'
    if exploring:
        return 'curious'
    if re.search(r'\b(?:haha|hilarious|made me laugh|that.s funny|mazedaar|maza aa gaya|hansi aa gayi)\b|मज़ेदार|मजेदार|हँसी आ गई', answer):
        return 'amused'
    if re.search(r'\b(?:wow|whoa|unexpected|what a surprise|hairaan|arey wah)\b|हैरान|अरे वाह', answer):
        return 'surprised'
    if re.search(r'(?i)\b(?:congratulations|well done|that.s (?:great|wonderful)|glad to hear|happy for you|amazing|awesome|great news|bahut badhiya|badhaai|bahut achha)\b|बहुत बधिया|बधाई|बहुत अच्छा', answer):
        return 'happy'
    if re.search(r'\b(?:let.s (?:check|compare|work through)|first step|step by step|pay attention|focus on|pehla kadam|dhyan se)\b|ध्यान|पहला कदम', answer):
        return 'focused'
    if re.search(r'\b(?:let.s (?:look|explore|see)|i wonder|curious|look around|chalo dekhein|chalo dekhte hain)\b|चलो देखें|आइए देखें', answer):
        return 'curious'
    return 'neutral'


def visual_mood(emotion):
    """Convert an emotion tag (e.g., casual_shy) to visual mood for avatar expression.

    Uses the mapping from companion_studio_settings for consistency.
    """
    from companion_studio_settings import visual_mood as vsm
    return vsm(emotion)
