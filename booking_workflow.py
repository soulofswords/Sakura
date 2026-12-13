"""Safe travel and shopping preparation, ending in a provider handoff.

This module never books, orders or pays. It recognises an explicit request,
collects the few details needed for a useful search, then gives the owner a
provider link to finish the transaction themselves. State is kept per chat
channel and expires, so a half-finished request cannot resurface days later.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import quote_plus

from atomic_state import atomic_text, state_lock

PROFILE_DIR = Path(__file__).resolve().parent / 'desktop-profile'
DEFAULT_PATH = PROFILE_DIR / 'booking-workflow.json'
EXPIRY_SECONDS = 30 * 60
MAX_FIELD_LENGTH = 240

RETAILERS = {
    'amazon': ('Amazon', 'https://www.amazon.in/s?k='),
    'amazon.in': ('Amazon India', 'https://www.amazon.in/s?k='),
    'flipkart': ('Flipkart', 'https://www.flipkart.com/search?q='),
    'zepto': ('Zepto', 'https://www.zeptonow.com/search?query='),
    'blinkit': ('Blinkit', 'https://blinkit.com/s/?q='),
    'bigbasket': ('BigBasket', 'https://www.bigbasket.com/ps/?q='),
    'swiggy': ('Swiggy Instamart', 'https://www.swiggy.com/instamart/search?custom_back=true&query='),
}

_CANCEL = re.compile(r'^\s*(?:cancel|stop|never ?mind|forget (?:it|this|the request))\b', re.I)
_DENY = re.compile(r'^\s*(?:no|nope|not now|don\'t|do not)\b[.! ]*$', re.I)
_AFFIRM = re.compile(r'^\s*(?:yes|yeah|yep|ok(?:ay)?|sure|go ahead|proceed|confirm|do it|continue)\b', re.I)
_QUESTION = re.compile(r'^\s*(?:what|how|why|who|where|when|which|can you|could you|do you|does)\b', re.I)
_TRAVEL = re.compile(
    r'(?:\b(?:book|reserve|find|search|plan)\b.{0,45}\b(?:train|flight|ticket|trip|travel)\b'
    r'|\b(?:train|flight)\b.{0,30}\b(?:from|to)\b)', re.I)
_SHOPPING = re.compile(r'\b(?:buy|purchase|order|shop for)\b', re.I)
_FROM_TO = re.compile(
    r'\bfrom\s+(.+?)\s+to\s+(.+?)(?=\s+(?:on|for|tomorrow|today|next|with|in|at)\b|[,.;]|$)', re.I)
_TO = re.compile(r'\bto\s+([A-Za-z][\w .-]{1,45}?)(?=\s+(?:on|for|tomorrow|today|next|with|in|at)\b|[,.;]|$)', re.I)
_FROM = re.compile(r'\bfrom\s+([A-Za-z][\w .-]{1,45}?)(?=\s+(?:on|for|tomorrow|today|next|with|in|at)\b|[,.;]|$)', re.I)
_DATE = re.compile(
    r'\b(?:on|for|depart(?:ing)?(?:\s+on)?|travel(?:ling)?\s+on)\s+'
    r'(today|tomorrow|day after tomorrow|(?:next\s+)?(?:mon|tues|wednes|thurs|fri|satur|sun)day?'
    r'|\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\b', re.I)
_BARE_DATE = re.compile(
    r'\b(today|tomorrow|day after tomorrow|(?:next\s+)?(?:mon|tues|wednes|thurs|fri|satur|sun)day?'
    r'|\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\b', re.I)
_TRAVELERS = re.compile(r'\b(\d{1,2})\s*(?:passengers?|people|persons?|travell?ers?|adults?|tickets?)\b', re.I)
_FOR_PEOPLE = re.compile(r'\bfor\s+(\d{1,2})\s*(?:people|persons?|passengers?|travell?ers?|adults?)?\b', re.I)
_TRAVEL_CLASS = re.compile(
    r'\b(1ac|2ac|3ac|sl|sleeper|chair car|cc|executive|economy|business|first class)\b', re.I)
_QUOTED = re.compile(r'["\u201c]([^"\u201d]{2,120})["\u201d]')
_ITEMS = re.compile(
    r'\b(?:buy|purchase|order|shop for)\s+(.+?)(?=\s+(?:from|on|at|under|below|within|for|with|budget)\b|[,.;]|$)',
    re.I)
_BUDGET = re.compile(
    r'\b(?:under|below|within|budget(?:\s+(?:of|is))?|up to)\s*(?:\u20b9|rs\.?|inr)?\s*(\d+(?:\.\d+)?)',
    re.I)
_RUPEE = re.compile(r'\u20b9\s*(\d+(?:\.\d+)?)')


def _text(value):
    return re.sub(r'\s+', ' ', str(value or '')).strip()


def _clean_field(value):
    value = _text(value).strip(' .,;:-')
    return value[:MAX_FIELD_LENGTH] if value else ''


def _path(path=None):
    return Path(path) if path is not None else DEFAULT_PATH


def _load(path=None):
    target = _path(path)
    try:
        data = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('workflows'), dict):
        data = {'version': 1, 'workflows': {}}
    now = time.time()
    workflows = data['workflows']
    for channel in list(workflows):
        entry = workflows.get(channel)
        try:
            updated = float(entry.get('updated_at', 0) or 0) if isinstance(entry, dict) else 0
        except (TypeError, ValueError):
            updated = 0
        if not isinstance(entry, dict) or now - updated > EXPIRY_SECONDS:
            workflows.pop(channel, None)
    return data


def _save(data, path=None):
    atomic_text(_path(path), json.dumps(data, ensure_ascii=False, indent=2))


def _retailer(text):
    lowered = text.lower()
    for key in sorted(RETAILERS, key=len, reverse=True):
        if re.search(r'(?<![a-z0-9])' + re.escape(key) + r'(?![a-z0-9])', lowered):
            return key
    return ''


def detect(text):
    """Return a new request descriptor, or None for ordinary conversation."""
    text = _text(text)
    if not text:
        return None
    if re.search(r'\b(?:confirmation|pnr|order status|order number|order id|receipt|itinerary|tracking)\b', text, re.I):
        return None
    if re.search(r'\b(?:book|reserve)\s+(?:a\s+)?(?:table|meeting|appointment|room|hotel room)\b', text, re.I):
        return None
    if re.search(r'\border of operations\b', text, re.I):
        return None
    if re.search(r'\bbuy\s+(?:me\s+)?(?:some\s+)?time\b', text, re.I):
        return None
    if re.search(r'\bin order to\b', text, re.I):
        return None
    if _TRAVEL.search(text):
        service = 'train' if re.search(r'\btrain\b', text, re.I) else ('flight' if re.search(r'\bflight\b', text, re.I) else 'travel')
        return {'kind': 'travel', 'service': service}
    if _SHOPPING.search(text):
        return {'kind': 'shopping', 'retailer': _retailer(text)}
    return None


def _extract(kind, text, current=None):
    text = _text(text)
    fields = {}
    current = current or {}
    if kind == 'travel':
        match = _FROM_TO.search(text)
        if match:
            fields['origin'] = _clean_field(match.group(1))
            fields['destination'] = _clean_field(match.group(2))
        else:
            match = _TO.search(text)
            if match:
                fields['destination'] = _clean_field(match.group(1))
            match = _FROM.search(text)
            if match:
                fields['origin'] = _clean_field(match.group(1))
        match = _DATE.search(text) or _BARE_DATE.search(text)
        if match:
            fields['date'] = _clean_field(match.group(1))
        match = _TRAVELERS.search(text) or _FOR_PEOPLE.search(text)
        if match:
            fields['travelers'] = match.group(1)
        match = _TRAVEL_CLASS.search(text)
        if match:
            label = match.group(1).lower()
            fields['travel_class'] = {
                'sl': 'Sleeper', 'sleeper': 'Sleeper', '3ac': '3AC', '2ac': '2AC', '1ac': '1AC',
                'cc': 'Chair car', 'chair car': 'Chair car', 'executive': 'Executive',
                'economy': 'Economy', 'business': 'Business', 'first class': 'First class',
            }.get(label, label.title())
        if re.search(r'\btrain\b', text, re.I):
            fields['service'] = 'train'
        elif re.search(r'\bflight\b', text, re.I):
            fields['service'] = 'flight'
        return fields
    if kind == 'shopping':
        retailer = _retailer(text)
        if retailer:
            fields['retailer'] = retailer
        match = _QUOTED.search(text) or _ITEMS.search(text)
        if match:
            items = _clean_field(match.group(1))
            items = re.sub(r'^(?:a|an|the|some)\s+', '', items, flags=re.I)
            if re.match(r'(?i)^(?:from|on|at)\s+', items):
                items = ''
            if items:
                fields['items'] = items
        elif not _QUESTION.search(text) and len(text) <= 160 and not _AFFIRM.match(text) and not _BUDGET.search(text)                 and not re.match(r"(?i)\s*(?:i\s+don'?t\s+know|not sure|help)", text):
            # A follow-up such as "2 kg rice and milk" supplies the list directly.
            fields['items'] = _clean_field(text)
        match = _BUDGET.search(text) or _RUPEE.search(text)
        if match:
            fields['budget'] = match.group(1)
        return fields
    return fields


def _missing(kind, fields):
    if kind == 'travel':
        missing = []
        for key, label in (('origin', 'departure city'), ('destination', 'arrival city'), ('date', 'travel date')):
            if not fields.get(key):
                missing.append(label)
        return missing
    if kind == 'shopping':
        missing = []
        if not fields.get('retailer'):
            missing.append('retailer')
        if not fields.get('items'):
            missing.append('items')
        return missing
    return []


def _summary(entry):
    fields = entry.get('fields', {})
    if entry.get('kind') == 'travel':
        service = (fields.get('service') or 'travel').title()
        parts = [service]
        if fields.get('origin') or fields.get('destination'):
            parts.append((fields.get('origin') or '?') + ' to ' + (fields.get('destination') or '?'))
        if fields.get('date'):
            parts.append('on ' + fields['date'])
        parts.append(str(fields.get('travelers') or 1) + ' traveller' + ('' if str(fields.get('travelers') or 1) == '1' else 's'))
        if fields.get('travel_class'):
            parts.append(fields['travel_class'])
        return ', '.join(parts)
    retailer = fields.get('retailer') or ''
    parts = [RETAILERS.get(retailer, (retailer or 'a retailer', ''))[0], fields.get('items') or 'items']
    if fields.get('budget'):
        parts.append('budget Rs ' + fields['budget'])
    return ', '.join(parts)


def _handoff(entry):
    fields = entry.get('fields', {})
    if entry.get('kind') == 'travel':
        service = fields.get('service') or 'travel'
        query = ' '.join(value for value in (fields.get('origin', ''), 'to', fields.get('destination', ''), fields.get('date', '')) if value)
        if service == 'train':
            url = 'https://www.irctc.co.in/nget/train-search'
            provider = 'IRCTC'
        else:
            url = 'https://www.google.com/travel/flights?q=' + quote_plus(query)
            provider = 'Google Flights'
        reply = ('Travel handoff ready: ' + _summary(entry) + '.\n'
                 'Open ' + provider + ': ' + url + '\n'
                 'I have not booked a ticket or paid. Check the provider page, then complete the booking there.')
    else:
        retailer = fields.get('retailer') or ''
        name, base = RETAILERS.get(retailer, ('a retailer', 'https://www.google.com/search?q='))
        items = fields.get('items') or ''
        if retailer:
            url = base + quote_plus(items)
            provider = name
        else:
            url = base + quote_plus('buy ' + items)
            provider = 'a retailer search'
        reply = ('Shopping handoff ready: ' + _summary(entry) + '.\n'
                 'Open ' + provider + ': ' + url + '\n'
                 'I have not placed an order or paid. Check the item, delivery address and price, then check out on the retailer site.')
    return {'reply': reply, 'speech_reply': reply,
            'audio': None, 'response_kind': 'handoff',
            'booking_workflow': {'kind': entry.get('kind'), 'stage': 'handoff',
                                  'summary': _summary(entry), 'url': url,
                                  'payment_required': True, 'completed_here': False}}


def _instruction(entry):
    missing = _missing(entry.get('kind'), entry.get('fields', {}))
    label = 'Travel request' if entry.get('kind') == 'travel' else 'Shopping request'
    if missing:
        return (label + ' saved: ' + _summary(entry) + '.\n'
                'I still need: ' + ', '.join(missing) + '. Send them in one line. '
                'I will prepare a provider link; I cannot pay or complete the transaction.')
    return ('Ready for handoff: ' + _summary(entry) + '.\n'
            'Reply yes and I will give you the provider link. I have not booked or paid anything.')


def handle(text, channel='desktop', allow_new=True, path=None):
    """Continue or start a workflow. Returns a chat reply dict, or None."""
    text = _text(text)
    channel = str(channel or 'desktop')[:40]
    target = _path(path)
    with state_lock(target):
        data = _load(target)
        workflows = data.setdefault('workflows', {})
        entry = workflows.get(channel)
        cancel = bool(_CANCEL.match(text)) if text else False
        if entry and cancel:
            workflows.pop(channel, None)
            _save(data, target)
            return {'reply': 'Cancelled the active travel/shopping request. Nothing was booked, ordered or paid.',
                    'speech_reply': 'Cancelled the active request. Nothing was booked or paid.',
                    'audio': None, 'response_kind': 'booking_cancelled',
                    'booking_workflow': {'kind': entry.get('kind'), 'stage': 'cancelled', 'completed_here': False}}
        if entry:
            if _DENY.match(text):
                workflows.pop(channel, None)
                _save(data, target)
                return {'reply': 'Okay, I discarded that request. Nothing was booked, ordered or paid.',
                        'speech_reply': 'Okay, discarded. Nothing was booked or paid.', 'audio': None,
                        'response_kind': 'booking_cancelled',
                        'booking_workflow': {'kind': entry.get('kind'), 'stage': 'cancelled', 'completed_here': False}}
            replacement = detect(text) if text else None
            if replacement and replacement.get('kind') != entry.get('kind'):
                entry = None  # A new kind of request replaces the unfinished draft.
        if entry:
            fields = dict(entry.get('fields') or {})
            if _AFFIRM.match(text) and entry.get('stage') == 'confirm' and not _missing(entry.get('kind'), fields):
                workflows.pop(channel, None)
                _save(data, target)
                return _handoff(entry)
            update = _extract(entry.get('kind'), text, fields)
            if update:
                for key, value in update.items():
                    if value and value != fields.get(key):
                        fields[key] = value
                entry = {**entry, 'fields': fields, 'updated_at': time.time()}
                entry['stage'] = 'confirm' if not _missing(entry['kind'], fields) else 'collecting'
                workflows[channel] = entry
                _save(data, target)
                return {'reply': _instruction(entry), 'speech_reply': _instruction(entry).splitlines()[0],
                        'audio': None, 'response_kind': 'booking_workflow',
                        'booking_workflow': {'kind': entry['kind'], 'stage': entry['stage'],
                                              'missing': _missing(entry['kind'], fields),
                                              'summary': _summary(entry), 'completed_here': False}}
            # Ordinary chat in the middle of a request: leave the request intact.
            return None
        if not text:
            return None
        request = detect(text)
        if not request:
            return None
        if not allow_new:
            return {'needs_teacher': True, 'booking_workflow': {'kind': request['kind'], 'stage': 'blocked'},
                    'reply': 'Booking and shopping requests need Teacher mode so I can prepare them safely. Nothing has run.',
                    'speech_reply': 'Booking and shopping need Teacher mode. Nothing has run.', 'audio': None}
        fields = {key: value for key, value in request.items() if key != 'kind' and value}
        fields.update(_extract(request['kind'], text, fields))
        if request['kind'] == 'travel' and not fields.get('travelers'):
            fields['travelers'] = '1'
        entry = {'kind': request['kind'], 'fields': fields,
                 'stage': 'confirm' if not _missing(request['kind'], fields) else 'collecting',
                 'created_at': time.time(), 'updated_at': time.time()}
        workflows[channel] = entry
        _save(data, target)
        return {'reply': _instruction(entry), 'speech_reply': _instruction(entry).splitlines()[0],
                'audio': None, 'response_kind': 'booking_workflow',
                'booking_workflow': {'kind': entry['kind'], 'stage': entry['stage'],
                                      'missing': _missing(entry['kind'], fields),
                                      'summary': _summary(entry), 'completed_here': False}}


def status(channel='desktop', path=None):
    """Public state for the Companion UI. Never returns a stored address or payment data."""
    target = _path(path)
    with state_lock(target):
        data = _load(target)
        entry = data.get('workflows', {}).get(str(channel or 'desktop')[:40])
    if not entry:
        return {'active': False}
    return {'active': True, 'kind': entry.get('kind'), 'stage': entry.get('stage'),
            'summary': _summary(entry), 'fields': dict(entry.get('fields') or {}),
            'missing': _missing(entry.get('kind'), entry.get('fields') or {})}


def cancel(channel='desktop', path=None):
    target = _path(path)
    with state_lock(target):
        data = _load(target)
        entry = data.get('workflows', {}).pop(str(channel or 'desktop')[:40], None)
        if entry:
            _save(data, target)
    return {'cancelled': bool(entry), 'kind': (entry or {}).get('kind')}
