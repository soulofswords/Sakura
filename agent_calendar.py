"""Approval-aware Google Calendar access using Google's installed-app OAuth flow."""
import base64
import hashlib
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from agent_connections import secret_get, secret_set

AUTH_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
API_ROOT = 'https://www.googleapis.com/calendar/v3'
SCOPE = 'https://www.googleapis.com/auth/calendar.events.owned'
DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive'


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _invalid_grant(response):
    """Google refused the refresh token itself: revoked, expired, or the grant was removed."""
    try:
        return str(response.json().get('error', '')) == 'invalid_grant'
    except ValueError:
        return False


class GoogleCalendar:
    credential_slot = 'google-calendar'
    client_env = 'SAKURA_GOOGLE_OAUTH_CLIENT_ID'
    label = 'Google Calendar'
    required_scopes = (SCOPE,)

    def __init__(self):
        self.pending = None
        self.lock = threading.RLock()
        self.server = None
        self.credential_revision = 0

    def status(self):
        saved = secret_get(self.credential_slot)
        client_id = self._client_id(saved)
        token_client_id = saved.get('token_client_id') or saved.get('client_id')
        return {
            'configured': bool(client_id),
            'connected': bool(saved.get('refresh_token') and set(self.required_scopes) <= set(saved.get('scopes', []))
                              and token_client_id == client_id),
            'calendar': 'primary',
            'scope': SCOPE,
            'workspace_connected': bool(saved.get('refresh_token') and DRIVE_SCOPE in saved.get('scopes', []) and token_client_id == client_id),
            # Google already refused the stored grant. A silent retry cannot fix it, so the
            # panel can ask for the one sign-in that does instead of showing a dead connection.
            'reconnect_required': bool(saved.get('needs_consent')),
        }

    def _client_id(self, saved=None):
        """Use the app's registered Google client, with saved settings for older installs."""
        saved = saved if saved is not None else secret_get(self.credential_slot)
        app_client_id = os.environ.get(self.client_env, '').strip()
        return app_client_id or str(saved.get('client_id') or '').strip()

    def configure(self, client_id, client_secret=''):
        client_id = str(client_id or '').strip()
        client_secret = str(client_secret or '').strip()
        if not client_id or len(client_id) > 500 or not client_id.endswith('.apps.googleusercontent.com'):
            raise ValueError('Enter a valid Google OAuth Desktop app client ID.')
        if len(client_secret) > 500:
            raise ValueError('The Google OAuth client secret is too long.')
        with self.lock:
            saved = secret_get(self.credential_slot)
            if saved.get('client_id') != client_id:
                saved = {'client_id': client_id}
            if client_secret:
                saved['client_secret'] = client_secret
            secret_set(self.credential_slot, saved)
            self.credential_revision += 1
            self.pending = None
        return self.status()

    def authorize(self, workspace=False):
        with self.lock:
            saved = secret_get(self.credential_slot)
            client_id = self._client_id(saved)
            if not client_id:
                raise ValueError('Google sign-in is not configured in this Sakura build yet.')
            if self.pending and time.monotonic() - self.pending['created'] <= 600:
                raise ValueError(f'A {self.label} sign-in is already waiting for approval in your browser.')
            self.pending = None
            revision = self.credential_revision
        requested = set(self.required_scopes) | ({DRIVE_SCOPE} if workspace else set())
        state = secrets.token_urlsafe(32)
        verifier = _b64url(secrets.token_bytes(48))
        challenge = _b64url(hashlib.sha256(verifier.encode('ascii')).digest())
        owner = self

        class Callback(BaseHTTPRequestHandler):
            def do_GET(self):
                query = parse_qs(urlparse(self.path).query)
                code = query.get('code', [''])[0]
                received_state = query.get('state', [''])[0]
                error = query.get('error', [''])[0]
                try:
                    if error:
                        owner._fail_pending(received_state)
                        message = f'{owner.label} connection was cancelled. You can close this tab and try again.'
                        status_code = 400
                    elif not code:
                        raise ValueError('Google did not return an authorization code.')
                    else:
                        owner.callback(received_state, code)
                        message = f'{owner.label} is connected. You can return to Sakura Agent.'
                        status_code = 200
                except Exception as exc:
                    message = str(exc)[:500]
                    status_code = 400
                body = ('<!doctype html><meta charset="utf-8"><title>Sakura Google sign-in</title>'
                        '<main style="font:16px system-ui;max-width:600px;margin:12vh auto;padding:24px;'
                        'background:#15111f;color:#f0ebf8;border:1px solid #534165;border-radius:16px">'
                        '<h2>' + _html(owner.label) + '</h2><p>' + _html(message) + '</p>'
                        '<p>You may close this browser tab.</p></main>').encode('utf-8')
                self.send_response(status_code)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                return

        server = HTTPServer(('127.0.0.1', 0), Callback)
        server.timeout = 0.5
        redirect_uri = f'http://127.0.0.1:{server.server_port}'
        with self.lock:
            if self.pending or revision != self.credential_revision:
                server.server_close()
                raise ValueError(f'{self.label} sign-in changed. Try again.')
            self.server = server
            self.pending = {'state': state, 'verifier': verifier,
                            'redirect_uri': redirect_uri, 'created': time.monotonic(), 'client_id': client_id,
                            'scopes': sorted(requested), 'revision': revision}
        def wait_for_callback():
            try:
                deadline = time.monotonic() + 600
                while time.monotonic() < deadline:
                    with self.lock:
                        if not self.pending or self.pending['state'] != state:
                            break
                    server.handle_request()
            finally:
                server.server_close()
                with self.lock:
                    if self.server is server:
                        self.server = None
        threading.Thread(target=wait_for_callback, name='sakura-google-calendar-oauth', daemon=True).start()
        params = {
            'client_id': client_id, 'redirect_uri': redirect_uri,
            'response_type': 'code', 'scope': ' '.join(sorted(requested)), 'state': state,
            'code_challenge': challenge, 'code_challenge_method': 'S256',
            'access_type': 'offline',
        }
        # Ask for consent only when Google has to mint a refresh token: a brand new grant, or
        # one it has already refused. Asking every time was what made a reconnect feel like
        # signing in from scratch, when the stored grant was still good. A scope upgrade also
        # needs it, because without a fresh consent Google can answer with the old scope set
        # and the Calendar-to-files switch silently keeps its previous permissions.
        if (not saved.get('refresh_token') or saved.get('needs_consent')
                or not requested <= set(saved.get('scopes', []))):
            # select_account keeps the account chooser: consent alone answers with the
            # browser's default account once this client has been authorized before.
            params['prompt'] = 'consent select_account'
        return AUTH_URL + '?' + urlencode(params)

    def _fail_pending(self, state):
        with self.lock:
            pending = self.pending
            if not pending or not secrets.compare_digest(str(state), pending['state']):
                raise ValueError(f'{self.label} sign-in expired or state did not match. Start Connect again.')
            self.pending = None

    def callback(self, state, code):
        with self.lock:
            pending = self.pending
            if (not pending or not secrets.compare_digest(str(state), pending['state'])
                    or time.monotonic() - pending['created'] > 600):
                raise ValueError(f'{self.label} sign-in expired or state did not match. Start Connect again.')
            self.pending = None
        saved = secret_get(self.credential_slot)
        if self._client_id(saved) != pending['client_id']:
            raise ValueError('The Google OAuth client changed. Start Connect again.')
        data = {
            'client_id': pending['client_id'], 'code': code,
            'code_verifier': pending['verifier'], 'redirect_uri': pending['redirect_uri'],
            'grant_type': 'authorization_code',
        }
        if saved.get('client_secret'):
            data['client_secret'] = saved['client_secret']
        response = requests.post(TOKEN_URL, data=data, timeout=(5, 20), allow_redirects=False)
        if response.status_code != 200:
            raise ValueError(f'Google token exchange failed (HTTP {response.status_code}). Check the OAuth client and try again.')
        value = response.json()
        granted = value.get('scope', ' '.join(pending['scopes'])).split()
        # Google returns a refresh token only for a new grant. Keeping the stored one lets a
        # scope upgrade or a re-approval through without disconnecting the account.
        refresh = value.get('refresh_token') or saved.get('refresh_token')
        if not refresh or not set(self.required_scopes) <= set(granted):
            raise ValueError(f'Google did not grant {self.label} access. Check the OAuth consent screen and requested scopes.')
        saved.update(token_client_id=data['client_id'], refresh_token=refresh, access_token=value.get('access_token', ''),
                     expires_at=time.time() + int(value.get('expires_in', 3600)), scopes=granted)
        saved.pop('needs_consent', None)
        with self.lock:
            if pending['revision'] != self.credential_revision or self.pending:
                raise ValueError(f'{self.label} sign-in changed. Start Connect again.')
            secret_set(self.credential_slot, saved)
            self.credential_revision += 1
        return self.status()

    def disconnect(self):
        with self.lock:
            self.pending = None
            # The listener checks pending state at most every half second and
            # closes its own socket when it exits; avoid racing its handler.
            self.server = None
            saved=secret_get(self.credential_slot)
            # Keep the registered app configuration for the next sign-in.
            secret_set(self.credential_slot, {key:saved[key] for key in ('client_id','client_secret') if saved.get(key)})
            self.credential_revision += 1
        return {'ok': True}

    def config_fingerprint(self):
        saved = secret_get(self.credential_slot)
        return hashlib.sha256(self._client_id(saved).encode('utf-8')).hexdigest()

    def _auth(self):
        with self.lock:
            saved = secret_get(self.credential_slot)
            revision = self.credential_revision
        if (not saved.get('refresh_token') or not set(self.required_scopes) <= set(saved.get('scopes', []))
                or (saved.get('token_client_id') or saved.get('client_id')) != self._client_id(saved)):
            raise ValueError(f'Connect {self.label} first.')
        if saved.get('expires_at', 0) <= time.time() + 30:
            data = {'client_id': self._client_id(saved), 'refresh_token': saved['refresh_token'],
                    'grant_type': 'refresh_token'}
            if saved.get('client_secret'):
                data['client_secret'] = saved['client_secret']
            response = requests.post(TOKEN_URL, data=data, timeout=(5, 20), allow_redirects=False)
            if response.status_code != 200:
                if _invalid_grant(response):
                    # Remember why, so the next Connect asks for consent instead of silently
                    # repeating an exchange Google has already refused.
                    saved['needs_consent'] = True
                    with self.lock:
                        if revision == self.credential_revision:
                            secret_set(self.credential_slot, saved)
                raise ValueError(f'{self.label} token refresh failed (HTTP {response.status_code}). Reconnect the account.')
            token = response.json()
            if not token.get('access_token'):
                raise ValueError(f'Google did not return a {self.label} access token. Reconnect the account.')
            saved.update(access_token=token['access_token'], expires_at=time.time() + int(token.get('expires_in', 3600)))
            with self.lock:
                if revision != self.credential_revision:
                    raise ValueError(f'{self.label} connection changed. Try again.')
                secret_set(self.credential_slot, saved)
        return saved, {'Authorization': 'Bearer ' + saved['access_token']}

    def _request(self, method, path, params=None, payload=None):
        _saved, headers = self._auth()
        response = requests.request(method, API_ROOT + path, headers=headers, params=params,
                                    json=payload, timeout=(5, 20), allow_redirects=False)
        if response.status_code not in (200, 201):
            if response.status_code == 401:
                raise ValueError('Google rejected the Calendar access token. Reconnect Google Calendar.')
            raise ValueError(f'Google Calendar request failed (HTTP {response.status_code}). No write was retried.')
        return response.json() if response.content else {}

    def list_events(self, calendar_id='primary', time_min='', time_max='', query='', max_results=20):
        calendar_id = _calendar_id(calendar_id)
        params = {'maxResults': max_results, 'singleEvents': 'true', 'orderBy': 'startTime'}
        if time_min:
            params['timeMin'] = _rfc3339(time_min, 'Start of search range')
        if time_max:
            params['timeMax'] = _rfc3339(time_max, 'End of search range')
        if time_min and time_max and _instant(time_max) <= _instant(time_min):
            raise ValueError('The search end must be later than its start.')
        if query:
            params['q'] = str(query)[:200]
        result = self._request('GET', f'/calendars/{calendar_id}/events', params=params)
        return {'ok': True, 'events': [_event_summary(item) for item in result.get('items', [])[:50]],
                'calendar': result.get('summary', calendar_id)}

    def create_event(self, summary, start, end, calendar_id='primary', time_zone='', description='', location='', reminder_minutes=None):
        calendar_id = _calendar_id(calendar_id)
        start = _rfc3339(start, 'Event start')
        end = _rfc3339(end, 'Event end')
        if _instant(end) <= _instant(start):
            raise ValueError('The event end must be later than its start.')
        payload = {'summary': str(summary).strip(), 'start': {'dateTime': start}, 'end': {'dateTime': end}}
        if reminder_minutes is not None:
            if not isinstance(reminder_minutes,int) or not 0<=reminder_minutes<=40320:
                raise ValueError('Invalid notification timing.')
            payload['reminders']={'useDefault':False,'overrides':[{'method':'popup','minutes':reminder_minutes}]}
        if not payload['summary']:
            raise ValueError('Event title cannot be blank.')
        if time_zone:
            payload['start']['timeZone'] = payload['end']['timeZone'] = str(time_zone)[:100]
        if description:
            payload['description'] = str(description)[:8000]
        if location:
            payload['location'] = str(location)[:1000]
        result = self._request('POST', f'/calendars/{calendar_id}/events', payload=payload)
        return {'ok': True, 'created': True, 'event': _event_summary(result)}

    def update_event(self, event_id, calendar_id='primary', summary=None, start=None, end=None,
                     time_zone='', description=None, location=None):
        calendar_id = _calendar_id(calendar_id)
        event_id = str(event_id or '').strip()
        if not event_id or len(event_id) > 1024 or '/' in event_id:
            raise ValueError('Use the event ID returned by Google Calendar.')
        payload = {}
        if summary is not None:
            payload['summary'] = str(summary).strip()
            if not payload['summary']:
                raise ValueError('Event title cannot be blank.')
        if start is not None:
            payload['start'] = {'dateTime': _rfc3339(start, 'Event start')}
        if end is not None:
            payload['end'] = {'dateTime': _rfc3339(end, 'Event end')}
        if time_zone:
            for key in ('start', 'end'):
                if key in payload:
                    payload[key]['timeZone'] = str(time_zone)[:100]
        if ('start' in payload and 'end' in payload
                and _instant(payload['end']['dateTime']) <= _instant(payload['start']['dateTime'])):
            raise ValueError('The event end must be later than its start.')
        if description is not None:
            payload['description'] = str(description)[:8000]
        if location is not None:
            payload['location'] = str(location)[:1000]
        if not payload:
            raise ValueError('Specify at least one event field to change.')
        result = self._request('PATCH', f'/calendars/{calendar_id}/events/{event_id}', payload=payload)
        return {'ok': True, 'updated': True, 'event': _event_summary(result)}


def _calendar_id(value):
    value = str(value or 'primary').strip()
    if not value or len(value) > 500 or any(char in value for char in ('/', '?', '#', '\\')):
        raise ValueError('Enter a valid Google Calendar ID, or leave blank for primary.')
    return value


def _rfc3339(value, label):
    value = str(value or '').strip()
    # Require a time-zone suffix so event timing cannot silently depend on the PC's zone.
    import datetime
    try:
        parsed = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError(f'{label} must be an RFC3339 date and time with a time-zone offset.') from None
    if parsed.tzinfo is None or not value.endswith(('Z', '+00:00')) and not __import__('re').search(r'[+-]\d{2}:\d{2}$', value):
        raise ValueError(f'{label} must include a time zone offset, such as +05:30.')
    return value


def _instant(value):
    import datetime
    return datetime.datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(datetime.timezone.utc)


def _event_summary(item):
    limits = {'id': 1024, 'summary': 500, 'description': 1200, 'location': 300,
              'status': 40, 'htmlLink': 1000}
    result = {key: (str(item[key])[:limits[key]] if isinstance(item[key], str) else item[key])
              for key in limits if key in item}
    result.update({key: item[key] for key in ('start', 'end') if key in item})
    return result


def _html(value):
    import html
    return html.escape(str(value), quote=True)


google_calendar = GoogleCalendar()
