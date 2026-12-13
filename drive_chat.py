"""Bounded, deterministic Google Drive reading from Companion chat.

Only reads: a search returns file names, and "read <name>" opens the file's text for the
conversation. Nothing here renames, uploads or deletes anything, so Companion chat can
answer Drive questions without turning the conversation into an Agent task.
"""
import re
import threading

_BACKSLASH = chr(92)

_VERB = r'(?:search|find|look\s+(?:for|up)|locate|show\s+me|list)'
_AFTER_DRIVE = re.compile(
    r'\b' + _VERB + r'\s+(?:my\s+|the\s+)?(?:google\s+)?drive\b\s*(?:for|about|named|called)?\s*(?P<term>.*)$', re.I)
_BEFORE_DRIVE = re.compile(
    r'\b' + _VERB + r'\s+(?P<term>.+?)\s+(?:in|on|inside)\s+(?:my\s+|the\s+)?(?:google\s+)?drive\b', re.I)
_DRIVE_FIRST = re.compile(r'\b(?:google\s+)?drive\s+(?:search|for)\s+(?P<term>.+)$', re.I)
_NOISE = re.compile(r'^(?:the|a|an|my|some|any|file|files|document|documents|doc|docs)\s+', re.I)
_TAIL = re.compile(r'\s+(?:in|on|inside)\s+(?:my\s+|the\s+)?(?:google\s+)?drive\b|\s+(?:please|thanks|now)\b', re.I)
# A bare "drive" plus these words is a request for a listing, not a search term.
_EMPTY_TERMS = {'', 'files', 'file', 'documents', 'document', 'docs', 'doc', 'everything', 'all'}

_READ_VERB = re.compile(r'\b(?:read|open|summari[sz]e|go through)\b', re.I)
_FILENAME = re.compile(r'[^\s,;:]+\.(?:pdf|docx?|txt|csv|md|xlsx?|pptx?)\b', re.I)
_PRONOUN_FILE = re.compile(r'\b(?:the|that|this|your|my)\s+(?:[\w-]+\s+){0,2}(?:pdf|file|document|doc|resume|cv|sheet|spreadsheet|slides?)\b', re.I)
_ORDINAL = re.compile(r'\b(first|second|third)\s+(?:one|file|result)\b', re.I)
_CLOSE = re.compile(r'\b(?:close|forget|stop (?:reading|showing)|dismiss)\b.{0,24}\b(?:document|file|pdf|resume|drive)\b', re.I)
def _looks_local(value):
    return bool(re.search(r'\b[A-Za-z]:', value)) and ('/' in value or _BACKSLASH in value)
_TYPE_WORDS = {'pdf', 'file', 'document', 'doc', 'sheet', 'spreadsheet', 'slides', 'it', 'that', 'this', 'drive'}

OPEN_CHARS = 6000
OPEN_TURNS = 4
_MAX_BYTES = 10 * 1024 * 1024
_GOOGLE_DOC = 'application/vnd.google-apps.document'
_GOOGLE_SHEET = 'application/vnd.google-apps.spreadsheet'
_GOOGLE_SLIDES = 'application/vnd.google-apps.presentation'

_recent = {}
_open_docs = {}
_lock = threading.RLock()


def _clean(term):
    term = _TAIL.sub(' ', term or '')
    term = _NOISE.sub('', term.strip())
    term = re.sub(r'\s+', ' ', term).strip(" .,!?'\"")
    return term[:80]


def drive_term(text):
    """The Drive search term, '' for a Drive request without one, or None if this is not one."""
    if not isinstance(text, str) or not re.search(r'\bdrive\b', text, re.I):
        return None
    for pattern in (_AFTER_DRIVE, _BEFORE_DRIVE, _DRIVE_FIRST):
        match = pattern.search(text.replace('’', "'"))
        if match:
            term = _clean(match.group('term'))
            return '' if term.casefold() in _EMPTY_TERMS else term
    return None


def drive_request(text):
    return drive_term(text) is not None


def drive_command(text, channel='desktop'):
    """Answer a Drive search in one spoken sentence, or None when this is not a Drive request."""
    term = drive_term(text)
    if term is None:
        return None
    if not term:
        return 'Tell me the name to look for, for example: search Drive for resume.'
    status_message = _not_connected()
    if status_message:
        return status_message
    import agent_google
    try:
        found = agent_google.execute('google.drive.search', {'name': term})
    except Exception as error:
        return 'The Drive search did not complete: ' + str(error)[:240]
    files = [item for item in (found.get('files') or []) if isinstance(item, dict) and item.get('name')]
    with _lock:
        _recent[channel] = files[:8]
    if not files:
        return 'I could not find a Drive file matching "' + term + '".'
    names = [str(item['name'])[:90] for item in files[:3]]
    kinds = {'application/vnd.google-apps.spreadsheet': 'a spreadsheet',
             'application/vnd.google-apps.document': 'a document',
             'application/vnd.google-apps.presentation': 'a presentation',
             'application/pdf': 'a PDF'}
    kind = kinds.get(str(files[0].get('mimeType', '')))
    count = len(files)
    reply = f'I found {count} Drive file' + ('' if count == 1 else 's') + ' for "' + term + '": ' + ', '.join(names) + '.'
    if kind:
        reply += ' The first one is ' + kind + '.'
    return reply


def _not_connected():
    from agent_calendar import google_calendar
    status = google_calendar.status()
    if not status.get('connected') or not status.get('workspace_connected'):
        return ('Google Drive is not connected yet. Open Agent, Connections, sign in with Google '
                'and include Drive, Docs and Sheets.')
    return ''


def _read_name(text):
    """The file the user asked to read: a filename, an ordinal, or a named kind."""
    name = _FILENAME.search(text)
    if name:
        return 'name', name.group(0)
    ordinal = _ORDINAL.search(text)
    if ordinal:
        return 'ordinal', ordinal.group(1).casefold()
    pronoun = _PRONOUN_FILE.search(text)
    if pronoun:
        word = 'resume' if re.search(r'resume|cv', pronoun.group(0), re.I) else _clean(pronoun.group(0))
        return 'kind', word
    return None, ''


def open_document(text, channel='desktop'):
    """Open a Drive file for this conversation.

    Returns {'attachment': …} to hand to the reply, {'reply': …, 'final': True} when the
    answer is already decided, or None when the line is not a request to read a file.
    """
    if not isinstance(text, str):
        return None
    if _CLOSE.search(text):
        with _lock:
            opened = _open_docs.pop(channel, None)
        name = (opened or {}).get('attachment', {}).get('name')
        return {'reply': ('Closed ' + name + '.') if name else 'No document was open.', 'final': True}
    if _looks_local(text) or not _READ_VERB.search(text):
        return None                      # a local path belongs to the file tools, not Drive
    how, value = _read_name(text)
    if how is None:
        return None
    message = _not_connected()
    if message:
        return {'reply': message, 'final': True}
    with _lock:
        recent = list(_recent.get(channel) or [])
        opened = _open_docs.get(channel)
    if how == 'ordinal':
        index = {'first': 0, 'second': 1, 'third': 2}.get(value, 0)
        if index >= len(recent):
            return {'reply': 'That list had only ' + str(len(recent)) + ' file'
                    + ('' if len(recent) == 1 else 's') + '.', 'final': True}
        item = recent[index]
    elif how == 'kind' and opened and value.casefold() in _TYPE_WORDS | {'resume', 'cv'}:
        item = opened['attachment']
    else:
        if not value or value.casefold() in _TYPE_WORDS:
            return {'reply': 'Tell me which file, for example: read Gaurang_Bhogle_AI_Resume.pdf', 'final': True}
        item = _find(value)
        if item is None:
            return {'reply': 'I could not find a Drive file matching "' + value + '".', 'final': True}
    try:
        text_out = _extract(item)
    except Exception as error:
        return {'reply': 'I could not read that file: ' + str(error)[:200], 'final': True}
    attachment = {'name': str(item.get('name') or 'document')[:120], 'kind': 'text',
                  'id': str(item.get('id') or ''), 'mimeType': str(item.get('mimeType') or ''),
                  'text': text_out[:OPEN_CHARS], 'truncated': len(text_out) > OPEN_CHARS}
    with _lock:
        _open_docs[channel] = {'attachment': attachment, 'remaining': OPEN_TURNS}
    return {'attachment': attachment, 'reply': '', 'final': False}


def _find(term):
    import agent_google
    found = agent_google.execute('google.drive.search', {'name': term})
    files = [item for item in (found.get('files') or []) if isinstance(item, dict) and item.get('id')]
    if not files:
        return None
    exact = [item for item in files
             if str(item.get('name', '')).casefold().startswith(term.casefold())]
    return (exact or files)[0]


def _extract(item):
    import requests
    from agent_calendar import google_calendar
    mime = str(item.get('mimeType') or '')
    root = 'https://www.googleapis.com/drive/v3/files/' + str(item['id'])
    saved, headers = google_calendar._auth()
    if mime in (_GOOGLE_DOC, _GOOGLE_SHEET, _GOOGLE_SLIDES):
        export = {_GOOGLE_DOC: 'text/plain', _GOOGLE_SHEET: 'text/csv', _GOOGLE_SLIDES: 'text/plain'}[mime]
        response = requests.get(root + '/export', headers=headers, params={'mimeType': export},
                                timeout=(5, 60), allow_redirects=False)
        if response.status_code != 200:
            raise ValueError('Google returned HTTP ' + str(response.status_code) + ' for that export.')
        return response.content.decode('utf-8', 'replace')
    response = requests.get(root, headers=headers, params={'alt': 'media'},
                            timeout=(5, 60), allow_redirects=False, stream=True)
    if response.status_code != 200:
        raise ValueError('Google returned HTTP ' + str(response.status_code) + ' for that download.')
    data = bytearray()
    for chunk in response.iter_content(16384):
        data.extend(chunk)
        if len(data) > _MAX_BYTES:
            raise ValueError('That file is larger than 10 MB.')
    from chat_attachments import extract_attachment
    return extract_attachment(str(item.get('name') or 'document'), bytes(data), max_text=None)['text']


def current_document(channel='desktop'):
    """The document still open for this conversation, consumed one turn at a time."""
    with _lock:
        opened = _open_docs.get(channel)
        if not opened:
            return None
        opened['remaining'] -= 1
        if opened['remaining'] < 1:
            _open_docs.pop(channel, None)
        return opened['attachment']
