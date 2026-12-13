"""Official Cubism Editor external API client for Sakura parameter preview."""
import json
import math
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from config import MODELS_DIR

from agent_connections import secret_get, secret_set


class EditorError(RuntimeError):
    pass


class CubismEditor:
    def __init__(self):
        self._lock = threading.RLock()
        self._lifecycle = threading.Lock()
        self._thread = None
        self._socket = None
        self._stop = threading.Event()
        self._pending = None
        self._clear_requested = False
        self._export_events = deque(maxlen=100)
        self._export_id = 0
        self._export_model = None
        self._export_url = ''
        self._feed_values = []
        self._feed_model_uid = ''
        self._feed_updated_at = 0.0
        self._status = dict(state='disconnected', connected=False, approved=False,
                            model_uid='', matched_parameters=0, sent_frames=0, error='', port=22033, sync_enabled=True,
                            exports_enabled=False, exports_subscribed=False, exports_error='',
                            feed_enabled=False, feed_parameters=0, feed_error='')

    def status(self):
        with self._lock:
            return dict(self._status)

    def _update(self, **values):
        with self._lock:
            self._status.update(values)

    def connect(self, port=22033):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Cubism Editor port must be an integer from 1 to 65535.')
        with self._lifecycle:
            self._disconnect()
            self._stop = threading.Event()
            self._clear_requested = False
            self._update(state='connecting', port=port, error='', sent_frames=0, sync_enabled=True)
            self._thread = threading.Thread(target=self._run, args=(port,), daemon=True, name='cubism-editor')
            self._thread.start()
        return self.status()

    def disconnect(self):
        with self._lifecycle:
            self._disconnect()
        return self.status()

    def _disconnect(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=4)
            if self._thread.is_alive():
                socket = self._socket
                if socket:
                    socket.close()
                self._thread.join(timeout=4)
            if self._thread.is_alive():
                raise ValueError('The previous Cubism connection is still closing. Try again shortly.')
        with self._lock:
            self._pending = None
            self._feed_values = []
            self._feed_model_uid = ''
            self._feed_updated_at = 0.0
        self.configure_exports(False)
        self._update(state='disconnected', connected=False, approved=False, model_uid='', matched_parameters=0, error='',
                     feed_enabled=False, feed_parameters=0, feed_error='')

    def set_sync(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('Sync enabled must be a boolean.')
        with self._lock:
            self._status['sync_enabled'] = enabled
            self._pending = None
            if not enabled:
                self._clear_requested = True
            else:
                self._status['feed_enabled'] = False
                self._feed_values = []
                self._feed_model_uid = ''
                self._feed_updated_at = 0.0
                self._status['feed_parameters'] = 0
        return self.status()

    def set_feed(self, enabled):
        # Editor-to-Sakura is the inverse of streaming; running both would feed values back on themselves.
        if type(enabled) is not bool:
            raise ValueError('Feed enabled must be a boolean.')
        with self._lock:
            self._status['feed_enabled'] = enabled
            if enabled:
                self._status['sync_enabled'] = False
                self._pending = None
                self._clear_requested = True
            else:
                self._feed_values = []
                self._feed_model_uid = ''
                self._feed_updated_at = 0.0
                self._status['feed_parameters'] = 0
                self._status['feed_error'] = ''
        return self.status()

    def feed(self):
        with self._lock:
            age = time.monotonic() - self._feed_updated_at if self._feed_updated_at else None
            fresh = age is not None and age < 2.0
            return {'enabled': self._status['feed_enabled'],
                    'connected': self._status['connected'] and self._status['approved'],
                    'age_ms': round(age * 1000) if age is not None else None,
                    'model_uid': self._feed_model_uid if fresh else '',
                    'parameters': [dict(item) for item in self._feed_values] if fresh else [],
                    'error': self._status['feed_error']}

    def _poll_feed(self, socket):
        try:
            uid = self._request(socket, 'GetCurrentModelUID').get('ModelUID', '')
            if not isinstance(uid, str) or not uid:
                raise EditorError('InvalidModel')
            rows = self._request(socket, 'GetParameterValues', {'ModelUID': uid}).get('Parameters', [])
            values = []
            if isinstance(rows, list):
                for item in rows[:2000]:
                    if not isinstance(item, dict):
                        continue
                    identifier, value = item.get('Id'), item.get('Value')
                    if isinstance(identifier, str) and 1 <= len(identifier) <= 256 and type(value) in (int, float) and math.isfinite(value):
                        values.append({'Id': identifier, 'Value': value})
            with self._lock:
                self._feed_values = values
                self._feed_model_uid = uid
                self._feed_updated_at = time.monotonic()
            self._update(feed_parameters=len(values), feed_error='')
        except EditorError as error:
            message = str(error)
            if message == 'InvalidModel':
                message = "Select the model track in Cubism Editor's animation timeline, or open an editable model."
            self._update(feed_error=message, feed_parameters=0)
            with self._lock:
                self._feed_values = []
                self._feed_model_uid = ''

    def submit(self, parameters):
        if not isinstance(parameters, list) or len(parameters) > 2000:
            raise ValueError('Send an array of up to 2000 Live2D parameters.')
        clean = []
        for item in parameters:
            if not isinstance(item, dict):
                raise ValueError('Each parameter needs an Id and numeric Value.')
            identifier, value = item.get('Id'), item.get('Value')
            if (not isinstance(identifier, str) or not 1 <= len(identifier) <= 256
                    or type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError('Each parameter needs a valid Id and finite numeric Value.')
            clean.append({'Id': identifier, 'Value': value})
        with self._lock:
            # Coalesce queued browser frames so a slow Editor never accumulates stale poses.
            if self._status['sync_enabled']:
                self._pending = (time.monotonic(), clean)
        return self.status()

    def configure_exports(self, enabled, model_url=''):
        if type(enabled) is not bool:
            raise ValueError('Export reload enabled must be a boolean.')
        model = None
        canonical = ''
        if enabled:
            if not isinstance(model_url, str) or len(model_url) > 2000:
                raise ValueError('Choose a Live2D model from the Sakura models library.')
            parsed = urlsplit(model_url)
            relative = unquote(parsed.path.removeprefix('/models/'))
            if (parsed.scheme or parsed.netloc or parsed.query or parsed.fragment
                    or not parsed.path.startswith('/models/') or '\\' in relative
                    or any(part in ('', '.', '..') for part in relative.split('/'))):
                raise ValueError('Choose a Live2D model from the Sakura models library.')
            try:
                root = Path(MODELS_DIR).resolve()
                model = (root / relative).resolve(strict=True)
                if not model.is_relative_to(root) or not model.is_file() or not model.name.lower().endswith('.model3.json'):
                    raise ValueError()
            except (OSError, ValueError):
                raise ValueError('Choose an existing Live2D model from the Sakura models library.') from None
            canonical = '/models/' + quote(model.relative_to(root).as_posix(), safe='/')
        with self._lock:
            self._export_model = model
            self._export_url = canonical
            self._export_events.clear()
            self._status.update(exports_enabled=enabled, exports_error='')
        return self.status()

    def exports(self, after=0):
        if type(after) is not int or after < 0:
            raise ValueError('Export cursor must be a nonnegative integer.')
        with self._lock:
            return {'events': [dict(item) for item in self._export_events if item['id'] > after],
                    'cursor': self._export_id, 'enabled': self._status['exports_enabled'],
                    'error': self._status['exports_error']}

    def _handle_export(self, message):
        kinds = {'NotifyMocFileExported': ('moc', 'Moc'), 'NotifyPhysicsFileExported': ('physics', 'Physics')}
        data = message.get('Data')
        if (message.get('Type') not in ('Event', 'Response') or message.get('Method') not in kinds
                or not isinstance(data, dict) or not isinstance(data.get('Path'), str)):
            return False
        with self._lock:
            if not self._status['exports_enabled'] or self._export_model is None:
                return True
            kind, reference = kinds[message['Method']]
            status = 'outside_library'
            try:
                root = Path(MODELS_DIR).resolve()
                exported = Path(data['Path'])
                if exported.is_absolute() and len(data['Path']) <= 4000:
                    exported = exported.resolve()
                    if exported.is_relative_to(root):
                        status = 'different_model'
                        model = self._export_model.resolve(strict=True)
                        if model.is_relative_to(root) and model.stat().st_size <= 2_000_000:
                            settings = json.loads(model.read_text(encoding='utf-8-sig'))
                            path = settings.get('FileReferences', {}).get(reference)
                            if isinstance(path, str) and (model.parent / path).resolve() == exported and exported.is_file():
                                status = 'ready'
            except (OSError, ValueError, TypeError, AttributeError):
                status = 'unavailable'
            self._export_id += 1
            event = {'id': self._export_id, 'kind': kind, 'status': status}
            if status == 'ready':
                event['model_url'] = self._export_url
            self._export_events.append(event)
        return True

    def _request(self, socket, method, data=None):
        identifier = uuid.uuid4().hex
        socket.send(json.dumps({'Type': 'Request', 'Method': method, 'RequestId': identifier, 'Data': data or {}}))
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            message = json.loads(socket.recv(timeout=max(.01, deadline - time.monotonic())))
            if self._handle_export(message):
                continue
            if message.get('Type') == 'Event':
                continue
            if message.get('RequestId') != identifier:
                continue
            response = message.get('Data') or {}
            if message.get('Type') == 'Error':
                raise EditorError(str(response.get('ErrorType', 'Editor request failed')))
            if message.get('Type') != 'Response' or not isinstance(response, dict):
                raise EditorError('Cubism Editor returned an invalid response.')
            return response
        raise TimeoutError('Cubism Editor response timed out.')

    def _run(self, port):
        from websockets.sync.client import connect
        try:
            with connect(f'ws://127.0.0.1:{port}', open_timeout=3, close_timeout=1,
                         max_size=2_000_000) as socket:
                self._socket = socket
                registration = {'Name': 'Sakura'}
                token = secret_get('cubism-editor').get('token')
                if token:
                    registration['Token'] = token
                result = self._request(socket, 'RegisterPlugin', registration)
                if not isinstance(result.get('Token'), str) or not result['Token']:
                    raise EditorError('Cubism Editor did not return a registration token.')
                secret_set('cubism-editor', {'token': result['Token']})
                self._update(connected=True, state='awaiting_approval')
                bounds = {}
                model_uid = ''
                applied_uid = ''
                approval_due = 0
                metadata_due = 0
                notifications_enabled = False
                while not self._stop.wait(1 / 15):
                    for _ in range(8):
                        try:
                            self._handle_export(json.loads(socket.recv(timeout=.001)))
                        except TimeoutError:
                            break
                    now = time.monotonic()
                    if now >= approval_due:
                        approved = self._request(socket, 'GetIsApproval').get('Result') is True
                        self._update(approved=approved, state=('ready' if self.status()['sync_enabled'] else 'paused') if approved else 'awaiting_approval')
                        approval_due = now + 1
                    if not self.status()['approved']:
                        continue
                    desired_exports = self.status()['exports_enabled']
                    if desired_exports != notifications_enabled:
                        try:
                            for method in ('NotifyMocFileExported', 'NotifyPhysicsFileExported'):
                                result = self._request(socket, method, {'Enabled': desired_exports})
                                if result.get('Accepted') is not True:
                                    raise EditorError('Export notification subscription was declined.')
                            self._update(exports_subscribed=desired_exports, exports_error='')
                        except EditorError:
                            self._update(exports_subscribed=False, exports_error='Cubism Editor could not enable export notifications. Reconnect and try again.')
                        notifications_enabled = desired_exports
                    with self._lock:
                        clear_requested = self._clear_requested
                        frame, self._pending = self._pending, None
                    if clear_requested:
                        if applied_uid:
                            try:
                                self._request(socket, 'ClearParameterValues', {'ModelUID': applied_uid})
                            except EditorError as error:
                                if str(error) != 'InvalidModel':
                                    self._update(error=str(error))
                                    continue
                        applied_uid = ''
                        with self._lock:
                            self._clear_requested = False
                        self._update(state='ready' if self.status()['sync_enabled'] else 'paused', matched_parameters=0, error='')
                    if self.status()['feed_enabled']:
                        self._poll_feed(socket)
                        continue
                    if not self.status()['sync_enabled']:
                        continue
                    if not frame or now - frame[0] > .5:
                        continue
                    try:
                        current_uid = self._request(socket, 'GetCurrentModelUID').get('ModelUID', '')
                        if not isinstance(current_uid, str) or not current_uid:
                            raise EditorError('InvalidModel')
                        if applied_uid and current_uid != applied_uid:
                            try:
                                self._request(socket, 'ClearParameterValues', {'ModelUID': applied_uid})
                            except EditorError as error:
                                if str(error) != 'InvalidModel':
                                    raise
                            applied_uid = ''
                        if current_uid != model_uid or now >= metadata_due:
                            parameters = self._request(socket, 'GetParameters', {'ModelUID': current_uid}).get('Parameters', [])
                            bounds = {p['Id']: p for p in parameters if isinstance(p, dict) and isinstance(p.get('Id'), str)}
                            model_uid = current_uid
                            metadata_due = now + 2
                        self._update(model_uid=model_uid)
                        values = []
                        for item in frame[1]:
                            parameter = bounds.get(item['Id'])
                            if parameter:
                                value = item['Value']
                                minimum, maximum = parameter.get('Min'), parameter.get('Max')
                                if type(minimum) in (int, float):
                                    value = max(minimum, value)
                                if type(maximum) in (int, float):
                                    value = min(maximum, value)
                                values.append({'Id': item['Id'], 'Value': value})
                        self._update(matched_parameters=len(values))
                        if values and self.status()['sync_enabled']:
                            self._request(socket, 'SetParameterValues', {'ModelUID': model_uid, 'Parameters': values})
                            applied_uid = model_uid
                            self._update(sent_frames=self.status()['sent_frames'] + 1)
                        self._update(state='streaming' if values else 'no_matching_parameters', error='')
                    except EditorError as error:
                        message = str(error)
                        if message == 'InvalidModel':
                            message = "Select the model track in Cubism Editor's animation timeline, or open an editable model."
                        self._update(error=message, state='awaiting_model', model_uid='', matched_parameters=0)
                        model_uid = ''
                if applied_uid:
                    try:
                        self._request(socket, 'ClearParameterValues', {'ModelUID': applied_uid})
                    except Exception:
                        pass
        except Exception as error:
            if not self._stop.is_set():
                # Never copy a server response into public status, because registration contains a token.
                detail = str(error) if isinstance(error, EditorError) else type(error).__name__
                self._update(state='error', error='Cubism Editor connection failed (' + detail + '). Enable its external application integration server and allow Sakura.')
        finally:
            self._socket = None
            self._update(connected=False, approved=False, exports_subscribed=False)


cubism_editor = CubismEditor()


def register_cubism_routes(app):
    from fastapi import APIRouter, Request
    from fastapi.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool
    routes = APIRouter(prefix='/api/vtuber/cubism')

    @routes.get('/status')
    def status():
        return cubism_editor.status()

    @routes.get('/exports')
    def exports(after: int = 0):
        try:
            return cubism_editor.exports(after)
        except ValueError as error:
            return JSONResponse({'error': str(error)}, status_code=400)

    @routes.get('/feed')
    def feed():
        return cubism_editor.feed()

    @routes.post('/{operation}')
    async def control(operation: str, request: Request):
        if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
            return JSONResponse({'error': 'Expected application/json.'}, status_code=415)
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({'error': 'Invalid JSON.'}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({'error': 'Expected a JSON object.'}, status_code=400)
        try:
            if operation == 'connect':
                return await run_in_threadpool(cubism_editor.connect, payload.get('port', 22033))
            if operation == 'disconnect':
                return await run_in_threadpool(cubism_editor.disconnect)
            if operation == 'exports':
                return cubism_editor.configure_exports(payload.get('enabled'), payload.get('model_url', ''))
            if operation == 'sync':
                return cubism_editor.set_sync(payload.get('enabled'))
            if operation == 'feed':
                return cubism_editor.set_feed(payload.get('enabled'))
            if operation == 'parameters':
                return cubism_editor.submit(payload.get('parameters'))
            return JSONResponse({'error': 'Unknown Cubism operation.'}, status_code=404)
        except ValueError as error:
            return JSONResponse({'error': str(error)}, status_code=400)

    app.include_router(routes)
