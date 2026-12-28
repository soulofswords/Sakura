"""Gemini image fallback for Sakura's image.generate step.

ComfyUI is Sakura's local drawing path; when this PC's ComfyUI cannot draw
(no install, not answering, or no checkpoints), image.generate falls back to
the Gemini API with the user's stored key. Any Gemini failure is raised as a
ValueError carrying Gemini's own reason, so the step reports it first.
"""

import base64
import json
from pathlib import Path

import requests

from credentials import get_gemini_key

MODEL = 'gemini-2.5-flash-image'
API = 'https://generativelanguage.googleapis.com/v1beta/models/'


def _brief(text):
    return ' '.join(str(text).split())[:240] or 'no detail from the API'


def generate(prompt, negative='', width=1024, height=1024, target=None,
             timeout_seconds=600, cancel_event=None):
    key = get_gemini_key()
    if not key:
        raise ValueError('Gemini image fallback is not configured: add a Gemini API key in Sakura Settings > AI.')
    instruction = prompt.strip()
    if negative.strip():
        instruction += '\nDo not include: ' + negative.strip()
    instruction += '\nDeliver a single image of %d by %d pixels.' % (width, height)
    payload = {'contents': [{'parts': [{'text': instruction}]}],
               'generationConfig': {'responseModalities': ['IMAGE']}}
    try:
        response = requests.post(API + MODEL + ':generateContent',
                                 headers={'x-goog-api-key': key, 'Content-Type': 'application/json'},
                                 json=payload, timeout=timeout_seconds)
    except requests.RequestException as error:
        raise ValueError('Gemini image API could not be reached (%s).' % _brief(error)) from None
    if response.status_code != 200:
        raise ValueError('Gemini image API rejected the request (%d): %s' % (response.status_code, _brief(response.text)))
    data = response.json()
    parts = ((data.get('candidates') or [{}])[0].get('content') or {}).get('parts') or []
    inline = next((part.get('inlineData', {}).get('data') for part in parts if part.get('inlineData')), None)
    if not inline:
        raise ValueError('Gemini returned no image: %s' % _brief(json.dumps(data)[:400]))
    if cancel_event is not None and cancel_event.is_set():
        raise ValueError('The image task was cancelled before the file was written.')
    destination = Path(target) if target else Path('images') / 'sakura-gemini.png'
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(base64.b64decode(inline))
    return [str(destination)]