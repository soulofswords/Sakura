"""Paired, locally approved manual desktop sessions. This does not dispatch Agent tools."""
import ctypes
from ctypes import wintypes
from io import BytesIO
import math
import secrets
import sys
import threading
import time

from fastapi import HTTPException, Request
from fastapi.responses import Response

IDLE_SECONDS = 30
MAX_SECONDS = 30 * 60


def interactive_desktop():
    if sys.platform != 'win32':
        return False
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user.OpenInputDesktop.restype = wintypes.HANDLE
    user.CloseDesktop.argtypes = [wintypes.HANDLE]
    user.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                              wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    handle = user.OpenInputDesktop(0, False, 1)  # DESKTOP_READOBJECTS
    if not handle:
        return False
    try:
        name = ctypes.create_unicode_buffer(64)
        needed = wintypes.DWORD()
        return bool(user.GetUserObjectInformationW(handle, 2, name, ctypes.sizeof(name),
                                                   ctypes.byref(needed))) and name.value.casefold() == 'default'
    finally:
        user.CloseDesktop(handle)


def capture_primary():
    from PIL import ImageGrab

    image = ImageGrab.grab(all_screens=False)
    image.thumbnail((1280, 900))
    data = BytesIO()
    image.convert('RGB').save(data, format='JPEG', quality=65)
    return data.getvalue()


def coordinate(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError('Touch coordinates must be between zero and one.')
    return round(value * 65535)


def manual_input(body):
    import desktop_control as desktop

    action = body.get('action')
    if action in ('click', 'drag', 'scroll'):
        fields = {'click': {'button', 'count'}, 'drag': {'to_x', 'to_y'}, 'scroll': {'direction', 'amount'}}
        if set(body) - {'session', 'action', 'x', 'y'} - fields[action]:
            raise ValueError('Unexpected pointer fields.')
        move = desktop._MOUSE_MOVE | desktop._MOUSE_ABSOLUTE
        start = desktop._mouse(move, coordinate(body.get('x')), coordinate(body.get('y')))
        if action == 'click':
            button, count = body.get('button', 'left'), body.get('count', 1)
            if button not in ('left', 'right') or type(count) is not int or count not in (1, 2):
                raise ValueError('Invalid mouse button or click count.')
            down, up = desktop._BUTTONS[button]
            desktop._send(start, desktop._mouse(down), desktop._mouse(up))
            if count == 2:
                desktop._send(desktop._mouse(down), desktop._mouse(up))
        elif action == 'drag':
            finish = desktop._mouse(move, coordinate(body.get('to_x')), coordinate(body.get('to_y')))
            desktop._send(start, desktop._mouse(desktop._MOUSE_LEFT_DOWN), finish,
                          desktop._mouse(desktop._MOUSE_LEFT_UP))
        else:
            direction, amount = body.get('direction'), body.get('amount', 1)
            if direction not in ('up', 'down') or type(amount) is not int or not 1 <= amount <= 8:
                raise ValueError('Invalid scroll direction or amount.')
            wheel = amount * desktop._WHEEL_DELTA * (1 if direction == 'up' else -1)
            desktop._send(start, desktop._mouse(desktop._MOUSE_WHEEL, data=wheel))
    elif action == 'key' and set(body) == {'session', 'action', 'combo'}:
        combo = body['combo']
        if not isinstance(combo, str) or len(combo) > 48:
            raise ValueError('Invalid keyboard shortcut.')
        codes = desktop._key_codes(combo)
        desktop._send(*([desktop._key(code) for code in codes] +
                        [desktop._key(code, desktop._KEY_UP) for code in reversed(codes)]))
    elif action == 'text' and set(body) == {'session', 'action', 'text'}:
        text = body['text']
        if (not isinstance(text, str) or not 1 <= len(text) <= 500
                or any(ord(character) < 32 for character in text)):
            raise ValueError('Enter up to 500 characters of plain text.')
        events = []
        data = text.encode('utf-16-le')
        for index in range(0, len(data), 2):
            scan = data[index] | (data[index + 1] << 8)
            events.append(desktop._key(0, desktop._KEY_UNICODE, scan))
            events.append(desktop._key(0, desktop._KEY_UNICODE | desktop._KEY_UP, scan))
        desktop._send(*events)
    else:
        raise ValueError('Unsupported manual desktop input.')


class MobileDesktop:
    def __init__(self, owner):
        self.owner = owner
        self.lock = threading.RLock()
        self.pending = None
        self.lease = None

    def attach(self, api):
        api.add_api_route('/desktop/session', self.start, methods=['POST'])
        api.add_api_route('/desktop/frame', self.frame, methods=['GET'])
        api.add_api_route('/desktop/input', self.input, methods=['POST'])
        api.add_api_route('/desktop/close', self.close, methods=['POST'])

    def _device(self, identity):
        with self.owner.lock:
            return next((device for device in self.owner.devices.values()
                         if self.owner.enabled and device.get('token_hash') == identity
                         and device.get('expires_at', 0) > time.time()), None)

    def _notify(self, active):
        with self.owner.lock:
            self.owner.commands.append({'type': 'desktop-session', 'active': active})

    def _expire(self, now):
        if self.lease and (now >= self.lease['until'] or now >= self.lease['idle']
                           or not self._device(self.lease['owner'])):
            self.lease = None
            self._notify(False)

    def revoke(self, identity=None):
        with self.lock:
            if self.pending and (identity is None or self.pending[0] == identity):
                self.pending = None
            if self.lease and (identity is None or self.lease['owner'] == identity):
                self.lease = None
                self._notify(False)

    def active(self):
        with self.lock:
            self._expire(time.monotonic())
            return self.lease is not None

    def _authorized(self, request, token):
        now = time.monotonic()
        self._expire(now)
        lease = self.lease
        if (not lease or not isinstance(token, str) or not secrets.compare_digest(lease['token'], token)
                or lease['owner'] != request.state.phone_identity or lease['host'] != request.client.host):
            raise HTTPException(403, 'The approved desktop session ended. Request access again on the phone.')
        if not interactive_desktop():
            self.revoke()
            raise HTTPException(409, 'Unlock Windows to use desktop control.')
        lease['idle'] = now + IDLE_SECONDS
        return lease

    async def start(self, request: Request):
        from native_consent import confirm
        from starlette.concurrency import run_in_threadpool

        body = await request.json()
        if body:
            raise HTTPException(400, 'The desktop session request must be empty.')
        if sys.platform != 'win32':
            raise HTTPException(409, 'Manual desktop control currently requires Windows.')
        identity = request.state.phone_identity
        device = self._device(identity)
        if device is None or not interactive_desktop():
            raise HTTPException(403, 'Pair the phone and unlock this PC first.')
        host = request.client.host
        pending = (identity, secrets.token_urlsafe(18))
        started = time.monotonic()
        with self.lock:
            self._expire(started)
            if self.pending or self.lease:
                raise HTTPException(409, 'A phone desktop session is active or waiting for PC approval.')
            self.pending = pending
        try:
            name = ''.join(char for char in str(device.get('name', 'Paired phone')) if char.isprintable())[:60]
            allowed = await run_in_threadpool(confirm, 'Allow manual phone control',
                {'phone': name, 'address': host, 'access': 'View the primary display and send mouse and keyboard input.',
                 'stop': 'Use Stop phone desktop control in the Sakura window. Sessions also expire automatically.'})
            with self.lock:
                now = time.monotonic()
                if (not allowed or self.pending != pending or now-started > 90
                        or not self._device(identity) or not interactive_desktop()):
                    raise HTTPException(403, 'Desktop access was declined, revoked, or expired.')
                token = secrets.token_urlsafe(32)
                self.lease = {'owner': identity, 'host': host, 'token': token, 'until': now + MAX_SECONDS,
                              'idle': now + IDLE_SECONDS, 'frame_at': 0.0, 'input_at': 0.0}
                self._notify(True)
                return {'session': token}
        finally:
            with self.lock:
                if self.pending == pending:
                    self.pending = None

    async def frame(self, request: Request):
        from starlette.concurrency import run_in_threadpool

        token = request.query_params.get('session')
        with self.lock:
            lease = self._authorized(request, token)
            now = time.monotonic()
            if now-lease['frame_at'] < .19:
                raise HTTPException(429, 'Please wait for the next desktop frame.')
            lease['frame_at'] = now
        try:
            jpeg = await run_in_threadpool(capture_primary)
        except OSError:
            raise HTTPException(503, 'The Windows desktop could not be captured.') from None
        with self.lock:
            self._authorized(request, token)
        return Response(jpeg, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})

    async def input(self, request: Request):
        body = await request.json()
        with self.lock:
            lease = self._authorized(request, body.get('session'))
            now = time.monotonic()
            if now-lease['input_at'] < .03:
                raise HTTPException(429, 'Wait briefly before the next input.')
            lease['input_at'] = now
            try:
                manual_input(body)
            except (ValueError, OSError, RuntimeError):
                raise HTTPException(400, 'Windows rejected the desktop input.') from None
        return {'ok': True}

    async def close(self, request: Request):
        body = await request.json()
        with self.lock:
            self._authorized(request, body.get('session'))
            self.revoke()
        return {'ok': True}
