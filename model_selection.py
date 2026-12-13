"""Spoken AI-model switching: “switch to the local model” means the 4B unless a model is named."""
import re

# Those categories own their own nouns, so “switch to the blushing voice” or “change the outfit model”
# never asks for an LLM; only a sentence that says “model” without one of them does.
_OTHER = re.compile(r'\b(?:voices?|personas?|tones?|speakers?|costumes?|outfits?|avatars?|expressions?|rooms?|themes?|backgrounds?)\b', re.I)
_MODEL_WORD = re.compile(r'\b(?:models?|llms?|ollama|qwen|gemma|llama|mistral|deepseek|phi\d*|colibri|native|\d+b)\b', re.I)
_LIST = re.compile(r'(?:^(?:what|which)\s+(?:ai\s+|local\s+)?models?\s+(?:do\s+(?:i|we|you)\s+have|are\s+(?:there|available|installed|here)'
                   r'|can\s+i\s+(?:use|choose|pick|hear))|^(?:list|show|tell me)\s+(?:me\s+)?(?:the\s+|available\s+|all\s+)*(?:ai\s+|local\s+)?models?'
                   r'|^models?\s*(?:list|options|choices)$)', re.I)
_SWITCH = re.compile(r'^(?:(?:switch|change|convert|move|go|come|fall)(?:\s+over)?(?:\s+back)?\s+to'
                     r'|use|(?:set|load)\s+(?:the\s+|your\s+|my\s+)*(?:ai\s+|language\s+)?model\s+to)\s+'
                     r'(?:the\s+|a\s+|an\s+|my\s+|your\s+|our\s+)*'
                     r'(?P<label>.{0,60}?)'
                     r'(?:\s+(?:ai\s+|language\s+)?(?:model|llm))?'
                     r'(?:\s+(?:instead|now|right\s+away|for\s+me|please))?$', re.I)
# Speech recognition often drops the tail of “switch to the local model”, leaving the bare intent.
_BARE = {'switch model', 'switch models', 'change model', 'change models', 'go local', 'back to local',
         'use local', 'local model', 'switch to local', 'use the local'}
# Words that only mean “one of the models on this PC” and name none of them.
_LOCAL_WORDS = {'local', 'ollama', 'offline', 'pc', 'my', 'our', 'this', 'the', 'small', 'ai', 'chat', 'model', 'models'}
# “Switch to the local model” picks the first of these that is installed: strong enough to be worth
# the wait, small enough to share the card with the avatar.
DEFAULT = ('qwen3-vl:4b', 'qwen3.5:4b', 'qwen3-vl:2b')


def _norm(text):
    return re.sub(r'[^a-z0-9]+', '', str(text or '').casefold())


# Speech recognition hears “to” as “2”, cuts the sentence with commas and writes “qwen” as “Quinn”,
# so the sentence is repaired before it is matched. These are the words a microphone really returns.
_TO = re.compile(r'\b(switch|change|convert|move|go|come|fall)(?:\s+over)?(?:\s+back)?\s+(?:2|too)\b', re.I)
_HEARD = {'quinn': 'qwen', 'qwin': 'qwen', 'quan': 'qwen', 'gwen': 'qwen', 'kwin': 'qwen'}


def _heard(sentence):
    # The colon stays: it is how a typed model id like qwen3-vl:4b-instruct is written, while a
    # comma or semicolon in this sentence is only ever the microphone pausing.
    sentence = _TO.sub(lambda part: part.group(1) + ' to', re.sub(r'[,;]+', ' ', sentence))
    return ' '.join(_HEARD.get(word, word) for word in sentence.split())


def _tokens(text):
    return {part for part in re.split(r'[^a-z0-9]+', str(text or '').casefold()) if part}


def _is_native(model):
    return str(model['name']).startswith('sakura-native:')


def _spoken(model):
    """The words a model answers to. An imported file keeps its own name plus “native”."""
    if _is_native(model):
        return _tokens(model.get('label', '')) | {'native', 'imported'}
    return _tokens(model['name']) | _tokens(model.get('label', ''))


def _haystack(model):
    # A Sakura-imported file is named by its content hash, and “bd6f9b…” happens to contain “2b”.
    if _is_native(model):
        return _norm(model.get('label', '')) + ' native imported'
    return _norm(model['name']) + _norm(model.get('label', ''))


def _covers(needed, available):
    """Whether every spoken word belongs to a model, so “qwen” reaches the qwen3 entries."""
    return all(any(word == other or (word.isalpha() and (other.startswith(word) or word.startswith(other)))
                   for other in available) for word in needed)


def request(text):
    """The model change asked for in this sentence: {'show':True}, {'label':…}, or None.

    An empty label means “any local model”, which resolve() answers with DEFAULT.
    """
    sentence = _heard(str(text or '').strip().lower().rstrip('.!?').strip())
    if not sentence:
        return None
    if _LIST.fullmatch(sentence):
        return {'show': True}
    if sentence in _BARE:
        return {'label': ''}
    if _OTHER.search(sentence) or not _MODEL_WORD.search(sentence):
        return None
    match = _SWITCH.fullmatch(sentence)
    if not match:
        return None
    label = (match.group('label') or '').strip()
    if label and all(word in _LOCAL_WORDS for word in label.split()):
        label = ''
    return {'label': label}


def _default(models):
    for prefix in DEFAULT:
        for model in models:
            if _norm(model['name']).startswith(_norm(prefix)):
                return model
    # No preferred size installed: a single model on the PC is still an unambiguous answer.
    return models[0] if len(models) == 1 else None


def resolve(label, models):
    """Which installed model a spoken name means: {'model':…}, {'ambiguous':…, 'options':…}
    or {'missing':…, 'options':…}.

    Nothing is guessed past the point of one clear match, because answering from the wrong model
    is worse than asking once. An empty label picks DEFAULT, which is what “the local model” means.
    """
    named = [model for model in models if model.get('name')]
    wanted = _norm(label)
    if not wanted:
        chosen = _default(named)
        return {'model': chosen} if chosen else {'missing': True, 'default': True, 'options': named}
    for model in named:
        if wanted == _norm(model['name']):
            return {'model': model}
    hits = [model for model in named if wanted in _haystack(model)]
    if not hits:
        # “qwen 4b” as two loose words: every spoken token has to appear in that model's own name.
        needed = _tokens(label)
        hits = [model for model in named if _covers(needed, _spoken(model))]
    if not hits:
        return {'missing': True, 'options': named}
    if len(hits) == 1:
        return {'model': hits[0]}
    # The same size word can exist twice on a real PC: “Qwen3-VL 4B” is both an Ollama tag and an
    # imported GGUF in the Local AI panel. Ollama is what Settings and vision use, so it answers.
    chat = [model for model in hits if model.get('engine') == 'ollama']
    if len(chat) == 1:
        return {'model': chat[0]}
    return {'ambiguous': True, 'options': hits}


def summary(models):
    """What Sakura can answer when asked which AI models exist."""
    if not models:
        return ('No AI models are installed on this PC yet. Download one in Settings, '
                'or import a file in the Local AI panel.')
    names = ', '.join(str(model.get('label') or model['name']) for model in models[:8])
    more = f', and {len(models) - 8} more' if len(models) > 8 else ''
    chosen = _default(models)
    default = (' “Switch to the local model” uses ' + str(chosen.get('label') or chosen['name']) + '.') if chosen else ''
    return 'I can answer with ' + names + more + '.' + default


def label_of(name):
    """How to say a model id out loud: qwen3-vl:4b-instruct becomes Qwen3-VL 4B."""
    family, _, tag = str(name or '').partition(':')
    if family == 'sakura-native':
        # An imported file registers its own display name; what is left in the id is a content hash.
        return 'Sakura Local AI'
    family = family.split('/')[-1].replace('instruct', '').strip('-_ ')
    size = re.search(r'\b(\d+(?:\.\d+)?)b\b', tag + ' ' + family, re.I)
    label = (family.title().replace('Vl', 'VL') or str(name)) if family else str(name)
    if size and size.group(1) + 'b' not in label.lower():
        label += ' ' + size.group(1) + 'B'
    return label
