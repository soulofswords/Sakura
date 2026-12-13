"""Twitch channel point redemptions over EventSub WebSocket. Read-only, own channel."""
import asyncio
import json
import threading
import time
from collections import deque

WS_URL = 'wss://eventsub.wss.twitch.tv/ws'


class PointsSetupError(ValueError):
    """Safe setup guidance that can be shown in the local status panel."""

def parse_event(message):
    metadata = message.get('metadata') or {}
    if metadata.get('message_type') != 'notification':
        return None
    event = (message.get('payload') or {}).get('event') or {}
    redemption = event.get('redemption') or event
    if not redemption.get('id'):
        return None
    reward = event.get('reward') or {}
    cost = reward.get('cost')
    return {'id': str(redemption['id'])[:64],
            'user': str(redemption.get('user_name') or '')[:40],
            'reward': str(reward.get('title') or 'reward')[:80],
            'reward_id': str(reward.get('id') or '')[:64],
            'cost': cost if isinstance(cost, int) else 0,
            'user_input': str(redemption.get('user_input') or '')[:200],
            'timestamp': int(time.time() * 1000)}

class TwitchPoints:
    def __init__(self):
        self.lock = threading.RLock()
        self.generation = 0
        self.events = deque(maxlen=30)
        self.status = 'Disconnected'
        self.connected = False
        self._close = None

    def stop(self):
        with self.lock:
            self.generation += 1
            close = self._close
            self._close = None
            self.connected = False
            self.events.clear()
            self.status = 'Disconnected'
        if close:
            try:
                close()
            except Exception:
                pass

    def start(self):
        from twitch_auth import credentials
        token = credentials().get('token', '')
        if not token:
            raise ValueError('Connect Twitch chat first, with a token that includes channel:read:redemptions.')
        self.stop()
        with self.lock:
            generation = self.generation
            self.status = 'Connecting to Twitch points…'
        threading.Thread(target=self._run, args=(token, generation), daemon=True, name='SakuraPoints').start()

    def _run(self, token, generation):
        try:
            asyncio.run(self._session(token, generation))
        except PointsSetupError as error:
            with self.lock:
                if generation == self.generation:
                    self.connected = False
                    self.status = str(error)
        except Exception:
            with self.lock:
                if generation == self.generation:
                    self.connected = False
                    self.status = 'Twitch points disconnected. Check the token scope, then reconnect.'

    async def _session(self, token, generation):
        import requests
        import websockets

        def validate():
            result = requests.get('https://id.twitch.tv/oauth2/validate', headers={'Authorization': 'OAuth ' + token}, timeout=10)
            data = result.json() if result.status_code == 200 else {}
            if 'channel:read:redemptions' not in data.get('scopes', []):
                raise PointsSetupError('The saved Twitch token lacks channel:read:redemptions. Sign in with Twitch again.')
            me = requests.get('https://api.twitch.tv/helix/users', headers={'Client-Id': data.get('client_id', ''), 'Authorization': 'Bearer ' + token}, timeout=10).json()
            identity = (me.get('data') or [None])[0]
            if not identity:
                raise PointsSetupError('Twitch could not identify the token owner. Sign in with Twitch again.')
            rewards = requests.get('https://api.twitch.tv/helix/channel_points/custom_rewards',
                params={'broadcaster_id': identity['id']},
                headers={'Client-Id': data['client_id'], 'Authorization': 'Bearer ' + token},
                timeout=10, allow_redirects=False)
            if rewards.status_code == 403:
                raise PointsSetupError('Twitch denied channel reward access. This channel may need Affiliate or Partner eligibility; check Channel Points in your Creator Dashboard.')
            if rewards.status_code != 200:
                raise PointsSetupError('Twitch could not check channel rewards. Check your sign-in and connection, then reconnect.')
            return data['client_id'], identity['id']

        client_id, user_id = await asyncio.to_thread(validate)
        loop = asyncio.get_running_loop()
        async with websockets.connect(WS_URL, ping_interval=None, open_timeout=15) as socket:
            with self.lock:
                if generation != self.generation:
                    return
                self._close = lambda: asyncio.run_coroutine_threadsafe(socket.close(), loop)
            welcome = json.loads(await asyncio.wait_for(socket.recv(), 15))
            session = (welcome.get('payload') or {}).get('session') or {}
            if welcome.get('metadata', {}).get('message_type') != 'session_welcome' or not session.get('id'):
                raise ValueError('Twitch EventSub did not open a session.')

            def subscribe():
                response = requests.post('https://api.twitch.tv/helix/eventsub/subscriptions',
                    headers={'Client-Id': client_id, 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
                    json={'type': 'channel.channel_points_custom_reward_redemption.add', 'version': '1',
                          'condition': {'broadcaster_user_id': user_id},
                          'transport': {'method': 'websocket', 'session_id': session['id']}}, timeout=15)
                if response.status_code not in (200, 202):
                    raise ValueError('Twitch rejected the points subscription.')
                return (response.json().get('data') or [{}])[0].get('status')

            if await asyncio.to_thread(subscribe) != 'enabled':
                raise ValueError('Twitch did not enable the points subscription.')
            with self.lock:
                if generation != self.generation:
                    return
                self.connected = True
                self.status = 'Watching channel point redemptions.'
            seen = {item['id'] for item in self.events}
            while generation == self.generation:
                # EventSub sends keepalives about every ten seconds; silence means the link died.
                message = json.loads(await asyncio.wait_for(socket.recv(), 30))
                item = parse_event(message)
                if item and item['id'] not in seen:
                    seen.add(item['id'])
                    with self.lock:
                        self.events.append(item)

    def poll(self):
        with self.lock:
            events = list(self.events)
            self.events.clear()
            return {'connected': self.connected, 'status': self.status, 'events': events}

points = TwitchPoints()
