"""Open the AI key screen when the user says they have one, instead of describing where it is."""
import re

_KEY = r'api[\s-]?key'
ASK = re.compile(
    r'\b(?:i|we)\s+(?:have|got|bought|added|saved)\s+(?:a\s+|the\s+|my\s+)?(?:new\s+|another\s+)?' + _KEY + r'\b'
    r'|\b(?:open|show|take me to|bring up)\b.{0,40}\b(?:settings|api[\s-]?key)\b'
    r'|\bwhere\s+(?:do|can|should)\s+i\s+(?:put|add|paste|enter)\b.{0,40}\b' + _KEY + r'\b', re.I)


def key_request(text):
    """True when the line is about adding an API key rather than a general question."""
    if not isinstance(text, str):
        return False
    return bool(ASK.search(text.replace('’', "'")))


def open_reply():
    return ('Opening Settings on the AI and LLM tab. Choose the provider, paste the key into '
            '"API key for selected provider" and save it. I will use it the next time ComfyUI '
            'is holding the graphics card.')
