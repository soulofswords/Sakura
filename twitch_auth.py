"""Twitch public-client device sign-in. Provider credentials stay encrypted locally."""
import re
import threading
import time
from urllib.parse import urlsplit

import requests
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from agent_connections import secret_get, secret_set

SCOPES = 'chat:read channel:read:redemptions'
CLIENT_ID = '2x2s0upmlllgkoihs2nzpmp25kw07q'
router = APIRouter(prefix='/api/twitch/auth')
_lock = threading.RLock()
_pending = None


def _post(endpoint, data):
    response = requests.post('https://id.twitch.tv/oauth2/' + endpoint, data=data,
                             timeout=(5, 15), allow_redirects=False)
    body = response.json()
    if not isinstance(body, dict):
        raise ValueError('Twitch returned an invalid response.')
    return response.status_code, body


def status():
    saved = secret_get('twitch-chat')
    config = secret_get('twitch-oauth')
    return {'connected': bool(saved.get('token')), 'username': saved.get('username', ''),
            'client_id': config.get('client_id', CLIENT_ID)}


def begin(client_id):
    global _pending
    if not isinstance(client_id, str) or not re.fullmatch(r'[A-Za-z0-9]{10,100}', client_id):
        raise ValueError('Enter the Client ID of your registered public Twitch application.')
    with _lock:
        code, data = _post('device', {'client_id': client_id, 'scopes': SCOPES})
        url = data.get('verification_uri', '')
        parsed = urlsplit(url)
        if code != 200 or parsed.scheme != 'https' or parsed.hostname != 'www.twitch.tv' or parsed.path != '/activate':
            raise ValueError('Twitch could not start sign-in. Check the public Client ID.')
        device = data.get('device_code')
        user = data.get('user_code')
        if not isinstance(device, str) or not isinstance(user, str):
            raise ValueError('Twitch did not provide a sign-in code.')
        interval = max(5, min(60, int(data.get('interval', 5))))
        expires = max(1, min(1800, int(data.get('expires_in', 1800))))
        _pending = {'device_code': device, 'client_id': client_id, 'interval': interval,
                    'next_poll': time.monotonic() + interval, 'expires': time.monotonic() + expires}
        secret_set('twitch-oauth', {'client_id': client_id})
        return {'verification_uri': url, 'user_code': user, 'interval': interval, 'expires_in': expires}


def _save_identity(client_id, body):
    token = body.get('access_token')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9]{10,200}', token):
        raise ValueError('Twitch did not return a usable access token.')
    response = requests.get('https://id.twitch.tv/oauth2/validate',
                            headers={'Authorization': 'OAuth ' + token}, timeout=(5, 15), allow_redirects=False)
    identity = response.json()
    if (response.status_code != 200 or identity.get('client_id') != client_id
            or not re.fullmatch(r'[A-Za-z0-9_]{1,25}', identity.get('login', ''))
            or not set(SCOPES.split()).issubset(identity.get('scopes', []))):
        raise ValueError('Twitch authorization is missing the required chat or reward permission.')
    saved = {'username': identity['login'], 'token': token, 'client_id': client_id,
             'refresh_token': body.get('refresh_token', ''),
             'expires_at': time.time() + max(0, int(identity.get('expires_in', 0)))}
    secret_set('twitch-chat', saved)
    return status()


def poll():
    global _pending
    with _lock:
        pending = _pending
        if not pending:
            return status()
        now = time.monotonic()
        if now >= pending['expires']:
            _pending = None
            raise ValueError('Twitch sign-in expired. Start sign-in again.')
        if now < pending['next_poll']:
            return {'pending': True}
        pending['next_poll'] = now + pending['interval']
        code, body = _post('token', {'client_id': pending['client_id'], 'device_code': pending['device_code'],
                                    'scopes': SCOPES, 'grant_type': 'urn:ietf:params:oauth:grant-type:device_code'})
        error = body.get('message', body.get('error', ''))
        if error in ('authorization_pending', 'slow_down'):
            if error == 'slow_down':
                pending['interval'] = min(60, pending['interval'] + 5)
                pending['next_poll'] = now + pending['interval']
            return {'pending': True}
        if code != 200:
            _pending = None
            raise ValueError('Twitch declined or expired sign-in. Start sign-in again.')
        _pending = None
        return _save_identity(pending['client_id'], body)


def credentials():
    with _lock:
        saved = secret_get('twitch-chat')
        if (saved.get('refresh_token') and saved.get('client_id')
                and time.time() + 120 >= saved.get('expires_at', 0)):
            code, body = _post('token', {'client_id': saved['client_id'],
                                       'refresh_token': saved['refresh_token'], 'grant_type': 'refresh_token'})
            if code != 200:
                raise ValueError('Twitch sign-in expired or was revoked. Sign in with Twitch again.')
            _save_identity(saved['client_id'], body)
            saved = secret_get('twitch-chat')
        return saved


def disconnect():
    global _pending
    with _lock:
        _pending = None
        from live_chat import chat
        from twitch_points import points
        chat.stop()
        points.stop()
        secret_set('twitch-chat', {})
        return status()


async def _call(function, *args):
    try:
        return await run_in_threadpool(function, *args)
    except (ValueError, requests.RequestException):
        return JSONResponse({'error': 'Twitch sign-in could not complete. Check the Client ID, authorization and connection.'}, 400)


@router.get('/status')
async def auth_status():
    return await _call(status)


@router.post('/start')
async def auth_start(payload: dict):
    return await _call(begin, payload.get('client_id') or CLIENT_ID)


@router.post('/poll')
async def auth_poll():
    return await _call(poll)


@router.post('/disconnect')
async def auth_disconnect():
    return await _call(disconnect)
