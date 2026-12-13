"""Loopback WebSocket API so external tools can drive the avatar. Off by default.

Plugins connect to ws://127.0.0.1:<port> with the shared key, send Request
messages, and the command runs inside the Sakura window over the internal
bridge, so all avatar logic stays where the viewer lives.
"""
from __future__ import annotations

import json
import queue
import secrets
import threading
import time

# This module uses postponed annotations, so the WebSocket type must be a real
# module-level name; FastAPI cannot resolve annotations imported inside a
# function and would turn the socket argument into a required query parameter.
from fastapi import WebSocket, WebSocketDisconnect

MAX_MESSAGE = 8192
RATE_LIMIT = 20
RESPONSE_TIMEOUT = 5.0
COMMANDS = {
    'get_status': (),
    'play_motion': ('group',),
    'set_expression': ('name',),
    'set_idle': ('idle', 'lost'),
    'screenshot': (),
}


def clean_args(command, args):
    if not isinstance(args, dict):
        return None, 'args must be an object.'
    allowed = COMMANDS[command]
    if any(key not in allowed for key in args):
        return None, 'Unknown argument for ' + command + '.'
    clean = {}
    for key, value in args.items():
        if isinstance(value, str):
            clean[key] = value[:200]
        elif value is None or isinstance(value, (bool, int, float)):
            clean[key] = value
        else:
            return None, 'Arguments must be text or numbers.'
    return clean, ''


class PluginHub:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending: dict[str, queue.Queue] = {}
        self.page = None
        self.server = None
        self.thread = None
        self.connections: set = set()
        self.vts_sessions: dict = {}
        self.generation = 0
        self.port = 0
        self.last_error = ''

    def saved_key(self):
        from agent_connections import secret_get
        return secret_get('plugin-api').get('key', '')

    def new_key(self):
        try:
            from vts_api import revoke_tokens
            revoke_tokens()
        except Exception:
            pass
        key = secrets.token_hex(16)
        from agent_connections import secret_set
        secret_set('plugin-api', {'key': key})
        return key

    def status(self):
        with self.lock:
            return {'enabled': self.server is not None, 'port': self.port,
                    'page_connected': self.page is not None, 'clients': len(self.connections),
                    'last_error': self.last_error}

    def attach_page(self, sender):
        with self.lock:
            self.page = sender

    def detach_page(self, sender):
        with self.lock:
            if self.page is sender:
                self.page = None

    def send_command(self, command, args):
        with self.lock:
            page = self.page
        if page is None:
            raise ValueError('The Sakura window is not connected to the plugin API.')
        request_id = secrets.token_hex(8)
        answer: queue.Queue = queue.Queue(maxsize=1)
        with self.lock:
            self.pending[request_id] = answer
        try:
            page({'id': request_id, 'command': command, 'args': args})
            return answer.get(timeout=RESPONSE_TIMEOUT)
        except queue.Empty:
            raise ValueError('The Sakura window did not answer in time.') from None
        finally:
            with self.lock:
                self.pending.pop(request_id, None)

    def resolve(self, message):
        if not isinstance(message, dict):
            return
        if message.get('type') == 'event':
            from vts_api import broadcast
            name = str(message.get('event') or '')[:64]
            senders = {}
            with self.lock:
                for connection, session in self.vts_sessions.items():
                    senders[session] = (lambda text, c=connection: c.send(text))
            broadcast(self, senders, name, message.get('data') if isinstance(message.get('data'), dict) else {})
            return
        request_id = str(message.get('id') or '')[:32]
        with self.lock:
            answer = self.pending.pop(request_id, None)
        if answer is None:
            return
        data = message.get('data')
        answer.put({'ok': bool(message.get('ok')),
                    'data': data if isinstance(data, dict) else {},
                    'error': str(message.get('error') or '')[:200]})

    def dispatch(self, request):
        response = {'message_type': 'Response', 'message_id': request.get('message_id') if isinstance(request.get('message_id'), (str, int)) else None}
        if request.get('message_type') != 'Request':
            return {**response, 'success': False, 'message': 'Only Request messages are accepted.'}
        command = request.get('command')
        if command not in COMMANDS:
            return {**response, 'success': False, 'message': 'Unknown command. Supported: ' + ', '.join(sorted(COMMANDS)) + '.'}
        args, problem = clean_args(command, request.get('args') or {})
        if problem:
            return {**response, 'success': False, 'message': problem}
        try:
            outcome = self.send_command(command, args)
        except ValueError as exc:
            return {**response, 'success': False, 'message': str(exc)}
        if not outcome['ok']:
            return {**response, 'success': False, 'message': outcome['error'] or 'The command failed.'}
        return {**response, 'success': True, 'data': outcome['data']}

    def start(self, port=8001):
        from websockets.exceptions import ConnectionClosed
        from websockets.http11 import Response
        from websockets.datastructures import Headers
        from websockets.sync.server import serve
        key = self.saved_key() or self.new_key()
        with self.lock:
            if self.server is not None and self.port == int(port):
                return self.port
            running = self.server is not None
            self.generation += 1
            generation = self.generation
        if running:
            # An explicit port change restarts the listener instead of
            # silently keeping the old bound port.
            self.stop()
        hub = self

        def process_request(connection, request):
            provided = request.headers.get('x-sakura-plugin-key', '')
            if provided and not secrets.compare_digest(provided.encode('utf-8', 'replace'), key.encode()):
                return Response(401, 'Unauthorized', Headers([('content-type', 'text/plain')]))
            return None

        def handler(connection):
            from vts_api import Session, handle as vts_handle
            vts_session = Session()
            vts_session.trusted_transport = secrets.compare_digest(
                connection.request.headers.get('x-sakura-plugin-key', '').encode('utf-8', 'replace'), key.encode())
            with hub.lock:
                if hub.generation != generation:
                    return
                hub.connections.add(connection)
                hub.vts_sessions[connection] = vts_session
            stamps = []
            try:
                while True:
                    with hub.lock:
                        if hub.generation != generation:
                            break
                    try:
                        raw = connection.recv(timeout=1.0)
                    except TimeoutError:
                        continue
                    except ConnectionClosed:
                        break
                    stamps[:] = [stamp for stamp in stamps if time.monotonic() - stamp < 1.0]
                    if len(raw) > MAX_MESSAGE or len(stamps) >= RATE_LIMIT:
                        connection.send(json.dumps({'message_type': 'Response', 'success': False,
                                                    'message': 'Message too large or rate limit exceeded (20 requests/second).'}))
                        continue
                    stamps.append(time.monotonic())
                    try:
                        request = json.loads(raw)
                        if not isinstance(request, dict):
                            raise ValueError('not an object')
                    except ValueError:
                        connection.send(json.dumps({'message_type': 'Response', 'success': False, 'message': 'Send one JSON object per message.'}))
                        continue
                    if 'messageType' in request or 'apiName' in request:
                        connection.send(json.dumps(vts_handle(hub, request, vts_session)))
                        continue
                    if not vts_session.trusted_transport:
                        connection.send(json.dumps({'message_type': 'Response', 'success': False,
                                                    'message': 'Sakura commands require the plugin key.'}))
                        continue
                    connection.send(json.dumps(hub.dispatch(request)))
            except OSError:
                pass
            finally:
                with hub.lock:
                    hub.connections.discard(connection)
                    hub.vts_sessions.pop(connection, None)
                try:
                    connection.close()
                except OSError:
                    pass

        try:
            server = serve(handler, '127.0.0.1', port, process_request=process_request)
        except OSError as exc:
            with hub.lock:
                hub.last_error = 'The plugin port is busy: ' + exc.__class__.__name__
            raise ValueError('The plugin API could not bind port %d. Close the other app or pick another port.' % port) from None
        sockets = getattr(server, 'sockets', None) or [server.socket]
        bound = sockets[0].getsockname()[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True, name='SakuraPluginAPI')
        thread.start()
        with self.lock:
            self.server = server
            self.thread = thread
            self.port = bound
        return bound

    def stop(self):
        with self.lock:
            server = self.server
            connections = list(self.connections)
            self.server = None
            self.thread = None
            self.port = 0
            self.generation += 1
            self.connections.clear()
        if server:
            try:
                server.shutdown()
            except OSError:
                pass
        for connection in connections:
            try:
                connection.close()
            except OSError:
                pass


hub = PluginHub()


def install_plugin_api(app):
    import asyncio
    from urllib.parse import urlsplit

    from fastapi.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool

    @app.websocket('/api/plugins/bridge')
    async def plugin_bridge(socket: WebSocket):
        # HTTP middleware does not guard WebSocket handshakes; repeat the
        # cursor stream's same-origin desktop check before accepting the page.
        origin = socket.headers.get('origin', '')
        try:
            parsed = urlsplit(origin)
            local = parsed.hostname in ('127.0.0.1', 'localhost', '::1')
            same_origin = parsed.netloc.lower() == socket.headers.get('host', '').lower()
        except ValueError:
            local = same_origin = False
        from local_api_security import desktop_access_allowed
        if not local or not same_origin or parsed.scheme not in ('http', 'https') or not desktop_access_allowed(socket):
            await socket.close(code=1008)
            return
        await socket.accept()
        loop = asyncio.get_running_loop()

        def sender(payload):
            loop.call_soon_threadsafe(lambda: asyncio.ensure_future(socket.send_json(payload)))

        hub.attach_page(sender)
        try:
            while True:
                message = await socket.receive_json()
                hub.resolve(message)
        except (WebSocketDisconnect, ValueError, OSError, RuntimeError):
            pass
        finally:
            hub.detach_page(sender)

    @app.get('/api/plugins/status')
    async def plugins_status():
        from agent_connections import secret_get
        status = await run_in_threadpool(hub.status)
        status['key'] = secret_get('plugin-api').get('key', '')
        return status

    @app.post('/api/plugins/configure')
    async def plugins_configure(payload: dict):
        if type(payload.get('enabled')) is not bool:
            return JSONResponse({'error': 'enabled must be true or false'}, 400)
        try:
            port = int(payload.get('port') or 8001)
        except (TypeError, ValueError):
            return JSONResponse({'error': 'Port must be a number.'}, 400)
        if not 1024 <= port <= 65535:
            return JSONResponse({'error': 'Use a port between 1024 and 65535.'}, 400)
        if payload.get('regenerate'):
            if hub.status()['enabled']:
                await run_in_threadpool(hub.stop)
            await run_in_threadpool(hub.new_key)
        try:
            if payload['enabled']:
                return {'ok': True, 'port': await run_in_threadpool(hub.start, port)}
            await run_in_threadpool(hub.stop)
        except ValueError as exc:
            return JSONResponse({'error': str(exc)}, 400)
        return {'ok': True}
