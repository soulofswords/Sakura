"""VTube Studio compatible plugin protocol on Sakura's existing loopback bridge.

VTube Studio's ecosystem talks one WebSocket protocol: an envelope with apiName/apiVersion/
messageType/requestID/data, per-plugin authentication tokens, permission requests, request/response
names, and subscribed events. Sakura's own plugin API keeps working; this module adds the VTS
dialect in front of the same page bridge, so the window still owns all model state.

Scope: the requests in REQUESTS are answered from the running viewer. Requests a Sakura build does
not implement answer with a normal VTS error object (errorID + message) instead of breaking the
socket. Everything is loopback-only and requires the plugin API to be enabled in Settings.
"""
from __future__ import annotations

import re
import secrets
import time

API_NAME = 'VTubeStudioPublicAPI'
API_VERSION = '1.0'
TOKEN_SLOT = 'vts-plugin-tokens'
KNOWN_PERMISSIONS = ('LoadCustomImagesAsItems',)
EVENT_NAMES = {
    'ModelLoadedEvent', 'ModelMovedEvent', 'TrackingStatusChangedEvent', 'ItemEvent',
    'BackgroundChangedEvent', 'ModelConfigChangedEvent', 'HotkeyTriggeredEvent',
}
MAX_NAME = 64
MAX_TOKEN = 128


class VtsError(Exception):
    def __init__(self, error_id, message):
        super().__init__(message)
        self.error_id = error_id
        self.message = message


class Session:
    """Per-websocket plugin session, mirroring VTS's authentication rules."""

    __slots__ = ('authenticated', 'plugin_name', 'plugin_developer', 'token', 'permissions', 'events', 'trusted_transport')

    def __init__(self):
        self.authenticated = False
        self.plugin_name = ''
        self.plugin_developer = ''
        self.token = ''
        self.permissions = set()
        self.events = set()
        self.trusted_transport = False


def _tokens():
    from agent_connections import secret_get

    value = secret_get(TOKEN_SLOT)
    return value if isinstance(value, dict) else {}


def _save_tokens(value):
    from agent_connections import secret_set

    secret_set(TOKEN_SLOT, value)


def _text(value, limit=MAX_NAME):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _bridge(hub, command, args):
    try:
        outcome = hub.send_command(command, args)
    except ValueError as exc:
        raise VtsError(100, str(exc)) from None
    if not outcome.get('ok'):
        raise VtsError(100, str(outcome.get('error') or 'The Sakura window could not complete the request.')[:300])
    data = outcome.get('data')
    return data if isinstance(data, dict) else {}


def _approve_plugin(name, developer):
    from native_consent import confirm
    return confirm('Connect avatar plugin', {'plugin': name, 'developer': developer,
                   'access': 'Read avatar state and control avatar parameters, expressions and stage items.'})


def _auth_token(data, session):
    name = _text(data.get('pluginName'))
    developer = _text(data.get('pluginDeveloper'))
    if not name:
        raise VtsError(101, 'pluginName is required.')
    if not developer:
        raise VtsError(102, 'pluginDeveloper is required.')
    icon = data.get('pluginIcon')
    if isinstance(icon, str) and len(icon) > 2_000_000:
        raise VtsError(103, 'pluginIcon is too large (limit about 1.5 MB).')
    if not session.trusted_transport and not _approve_plugin(name, developer):
        raise VtsError(50, 'The owner declined this plugin connection.')
    store = _tokens()
    for token, entry in store.items():
        if isinstance(entry, dict) and entry.get('pluginName') == name and entry.get('pluginDeveloper') == developer:
            return {'authenticationToken': token}
    token = secrets.token_hex(16)
    store[token] = {'pluginName': name, 'pluginDeveloper': developer, 'permissions': [],
                    'created': int(time.time())}
    _save_tokens(store)
    return {'authenticationToken': token}


def _authenticate(session, data):
    name = _text(data.get('pluginName'))
    developer = _text(data.get('pluginDeveloper'))
    token = _text(data.get('authenticationToken'), MAX_TOKEN)
    entry = _tokens().get(token)
    valid = (isinstance(entry, dict) and entry.get('pluginName') == name
             and entry.get('pluginDeveloper') == developer)
    if valid:
        session.authenticated = True
        session.plugin_name = name
        session.plugin_developer = developer
        session.token = token
        session.permissions = set(entry.get('permissions') or [])
        return {'authenticated': True, 'reason': 'Token valid. The plugin is authenticated for this session.'}
    session.authenticated = False
    return {'authenticated': False, 'reason': 'Authentication request failed: the token is invalid or was revoked.'}


def _permission(session, data):
    requested = _text(data.get('requestedPermission'))
    if requested not in KNOWN_PERMISSIONS:
        return {'grantSuccess': False, 'permissions': sorted(session.permissions)}
    store = _tokens()
    entry = store.get(session.token)
    if isinstance(entry, dict):
        permissions = set(entry.get('permissions') or [])
        permissions.add(requested)
        entry['permissions'] = sorted(permissions)
        store[session.token] = entry
        _save_tokens(store)
        session.permissions = permissions
    return {'grantSuccess': True, 'permissions': sorted(session.permissions)}


def _require_auth(session):
    if not session.authenticated:
        raise VtsError(100, 'Not authenticated. Request an authentication token, then authenticate this session.')


def _subscription(session, data):
    if 'eventName' in data:
        name = _text(data.get('eventName'), 64)
        if name not in EVENT_NAMES:
            raise VtsError(104, 'Unknown event name: ' + name)
        if data.get('subscribe') is False:
            session.events.discard(name)
        else:
            session.events.add(name)
    names = data.get('eventNames')
    if isinstance(names, list):
        for item in names[:len(EVENT_NAMES)]:
            name = _text(item, 64)
            if name in EVENT_NAMES:
                session.events.add(name)
    return {'subscribedEventCount': len(session.events)}


# messageType -> (needs auth, bridge command or callable)
REQUESTS = {
    'ParameterCreationRequest': (True, lambda hub, session, data: _custom_change(session, data)),
    'ParameterDeletionRequest': (True, lambda hub, session, data: _custom_change(session, data, delete=True)),
    'APIStateRequest': (False, lambda hub, session, data: {
        'active': True, 'vTubeStudioVersion': API_VERSION,
        'currentSessionAuthenticated': session.authenticated}),
    'AuthenticationTokenRequest': (False, lambda hub, session, data: _auth_token(data, session)),
    'AuthenticationRequest': (False, lambda hub, session, data: _authenticate(session, data)),
    'PermissionRequest': (True, lambda hub, session, data: _permission(session, data)),
    'EventSubscriptionRequest': (True, lambda hub, session, data: _subscription(session, data)),
    'AvailableModelsRequest': (True, 'vts_models'),
    'CurrentModelRequest': (True, 'vts_state'),
    'ModelLoadRequest': (True, 'vts_model_load'),
    'LoadModelFromURLRequest': (True, 'vts_model_url'),
    'MoveModelRequest': (True, 'vts_model_move'),
    'ExpressionStateRequest': (True, 'vts_expressions'),
    'ExpressionActivationRequest': (True, 'vts_expression'),
    'HotkeysInCurrentModelRequest': (True, 'vts_hotkeys'),
    'HotkeyTriggerRequest': (True, 'vts_hotkey'),
    'Live2DParameterListRequest': (True, 'vts_parameters'),
    'InputParameterListRequest': (True, 'vts_parameters'),
    'ParameterValueRequest': (True, 'vts_parameter_value'),
    'InjectParameterDataRequest': (True, 'vts_inject'),
    'ArtMeshListRequest': (True, 'vts_artmeshes'),
    'ArtMeshSelectionRequest': (True, 'vts_artmesh_select'),
    'ColorTintRequest': (True, 'vts_tint'),
    'ItemListRequest': (True, 'vts_items'),
    'ItemLoadRequest': (True, 'vts_item_load'),
    'ItemUnloadRequest': (True, 'vts_item_unload'),
    'ItemMoveRequest': (True, 'vts_item_move'),
    'ItemPinRequest': (True, 'vts_item_move'),
    'ItemSortRequest': (True, 'vts_item_sort'),
    'ItemAnimationControlRequest': (True, 'vts_item_anim'),
    'FaceFoundRequest': (True, 'vts_face_found'),
    'StatisticsRequest': (True, 'vts_statistics'),
    'VTSFolderInfoRequest': (True, 'vts_folders'),
    'GetCurrentModelPhysicsRequest': (True, 'vts_physics_get'),
    'SetCurrentModelPhysicsRequest': (True, 'vts_physics_set'),
    'PostProcessingListRequest': (True, 'vts_postfx_list'),
    'PostProcessingUpdateRequest': (True, 'vts_postfx_update'),
    'SceneColorOverlayInfoRequest': (True, 'vts_overlay_info'),
    'NDIConfigRequest': (True, 'vts_ndi'),
}

# Named for the reply but not implemented by this build. VTS clients get a normal error object.
UNSUPPORTED = {
}


def _custom_change(session, data, delete=False):
    from vts_custom_parameters import change
    try:
        return change(session.token, data, delete=delete)
    except ValueError as error:
        raise VtsError(100, str(error)) from None


def envelope(request, data=None, error_id=None, message=''):
    """One VTS reply: the request's name + 'Response', always with requestID and data."""
    kind = _text(request.get('messageType'), 64) or 'APIError'
    body = data if isinstance(data, dict) else {}
    if error_id is not None:
        body = {'errorID': int(error_id), 'message': str(message)[:300]}
    legacy = request.get('apiName') == 'VTubeStudio'
    response_type = kind + 'Response' if legacy else (kind[:-7] + 'Response' if kind.endswith('Request') else 'APIError')
    if error_id is not None and not legacy:
        response_type = 'APIError'
    return {
        'apiName': 'VTubeStudio' if legacy else API_NAME,
        'apiVersion': API_VERSION,
        'timestamp': int(time.time() * 1000),
        'messageType': response_type,
        'requestID': _text(request.get('requestID'), 128),
        'data': body,
    }


def handle(hub, request, session):
    """Answer one VTS request dict. Never raises: protocol errors become error replies."""
    kind = _text(request.get('messageType'), 64)
    if kind not in REQUESTS:
        if kind in UNSUPPORTED:
            return envelope(request, error_id=100, message='This request is not supported by Sakura yet: ' + kind)
        return envelope(request, error_id=100, message='Unknown request type: ' + (kind or '(none)'))
    needs_auth, target = REQUESTS[kind]
    try:
        if needs_auth:
            _require_auth(session)
        data = request.get('data') if isinstance(request.get('data'), dict) else {}
        if callable(target):
            body = target(hub, session, data)
        else:
            if request.get('apiName') == API_NAME and kind in (
                    'GetCurrentModelPhysicsRequest', 'SetCurrentModelPhysicsRequest',
                    'PostProcessingListRequest', 'PostProcessingUpdateRequest', 'SceneColorOverlayInfoRequest'):
                data = {**data, '_vtsCanonical': True,
                        '_pluginIdentity': session.token, '_pluginName': session.plugin_name}
            if kind in ('InputParameterListRequest', 'ParameterValueRequest', 'InjectParameterDataRequest'):
                from vts_custom_parameters import public
                data = {**data, '_customParameters': public()}
            if target == 'vts_model_url':
                from config import MODELS_DIR
                from model_url_import import import_url
                from native_consent import confirm
                from urllib.parse import quote
                imported = import_url(MODELS_DIR, data.get('url') or data.get('modelURL'),
                    lambda url: confirm('Download and load avatar model', {'plugin': session.plugin_name,
                        'url': url, 'operation': 'Download ZIP/VRM, validate and install in the model library.'}))
                body = _bridge(hub, 'vts_model_load', {'modelID': '/models/' + quote(imported['models'][0], safe='/')})
                body['importedModels'] = imported['models']
            else:
                body = _bridge(hub, target, data)
        return envelope(request, data=body)
    except VtsError as exc:
        return envelope(request, error_id=exc.error_id, message=exc.message)
    except Exception as exc:  # a plugin must never crash the socket
        return envelope(request, error_id=100, message=('Request failed: ' + str(exc))[:300])


def broadcast(hub, sessions, name, data):
    """Send one subscribed event to every authenticated VTS session that asked for it."""
    if name not in EVENT_NAMES:
        return
    payload = {'apiName': API_NAME, 'apiVersion': API_VERSION, 'timestamp': int(time.time() * 1000),
               'messageType': name, 'requestID': '', 'data': data if isinstance(data, dict) else {}}
    text = __import__('json').dumps(payload)
    for session, send in list(sessions.items()):
        if session.authenticated and name in session.events:
            try:
                send(text)
            except Exception:
                pass


def revoke_tokens():
    """Drop every issued plugin token (Settings -> Plugins -> regenerate)."""
    _save_tokens({})


def token_names():
    return sorted({str(entry.get('pluginName')) for entry in _tokens().values()
                   if isinstance(entry, dict) and entry.get('pluginName')})
