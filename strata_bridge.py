"""Strata desktop bridge for Sakura Agent mode.

Strata runs as a local desktop app with its own model engine. Before Sakura
hands the GPU to Strata it unloads its own local models (Ollama resident
models and the native llama.cpp worker) and asks ComfyUI to release its
cache, because Strata runs with its own model.

Strata's server speaks OpenAI's /v1/chat/completions on loopback, so a
successful connection also routes Sakura's chat through Strata's loaded
model (cloud provider 'strata'). Disconnecting restores the provider
Sakura was using before, so nothing stays hijacked.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import requests

import comfy_tools

WANTED = {'strata-desktop', 'strata'}
PROCS_DIR = Path(os.environ.get('LOCALAPPDATA', '')) / 'Strata' / 'procs'
_connected = False
_previous = None
_info = {}


def _process_names():
    """Lowercase executable names of running processes, best effort."""
    if os.name == 'nt' or shutil.which('tasklist'):
        done = subprocess.run(['tasklist', '/FO', 'CSV', '/NH'], capture_output=True,
                              text=True, timeout=20, errors='replace')
        return [line.strip().strip('"').split(',')[0].removesuffix('.exe').lower()
                for line in done.stdout.splitlines() if line.strip()]
    done = subprocess.run(['ps', '-eo', 'comm='], capture_output=True,
                          text=True, timeout=20, errors='replace')
    return [Path(line.strip()).name.lower() for line in done.stdout.splitlines() if line.strip()]


def running_processes():
    return sorted({name for name in _process_names() if name in WANTED})


def _arg(cmd, flag, default=None):
    if flag in cmd:
        index = cmd.index(flag)
        return cmd[index + 1] if index + 1 < len(cmd) else default
    return default


def _record_info(record):
    """Parse one procs/*.json record into {endpoint, model, key, source}, or None if not a server."""
    try:
        data = json.loads(record.read_text(encoding='utf-8'))
    except Exception:
        return None
    if data.get('role') != 'server':
        return None
    info = {'endpoint': '', 'model': '', 'key': '', 'source': str(record)}
    cmd = data.get('cmd') or []
    host = _arg(cmd, '--host', '127.0.0.1')
    port = _arg(cmd, '--port')
    ready = _arg(cmd, '--ready-file')
    config = _arg(cmd, '--config')
    if ready and Path(ready).exists():
        try:
            state = json.loads(Path(ready).read_text(encoding='utf-8'))
            info['endpoint'] = str(state.get('api_url', ''))
            info['model'] = str(state.get('model_id', ''))
        except Exception:
            pass
    if not info['endpoint'] and port:
        info['endpoint'] = 'http://%s:%s' % (host, port)
    if config and Path(config).exists():
        try:
            settings = json.loads(Path(config).read_text(encoding='utf-8'))
            info['key'] = str(settings.get('api_key', '') or info['key'])
            info['model'] = info['model'] or str(settings.get('model_name', ''))
        except Exception:
            pass
    if info['endpoint'] and not info['endpoint'].endswith('/v1'):
        info['endpoint'] = info['endpoint'].rstrip('/') + '/v1'
    return info


def _candidates():
    """Every server record, newest file first, so a stale leftover cannot shadow the live instance."""
    def mtime(path):
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0
    try:
        records = sorted(Path(PROCS_DIR).glob('*.json'), key=mtime, reverse=True) \
            if Path(PROCS_DIR).exists() else []
    except OSError:
        records = []
    found = []
    for record in records:
        info = _record_info(record)
        if info is not None:
            found.append(info)
    return found


def discover():
    """Find Strata's serving endpoint, model and key from its own records.

    The desktop app writes one JSON per child process under %LOCALAPPDATA%\\Strata\\procs.
    The 'server' record names the port, the host, its ready file and its instance
    config; the ready file carries the live api_url and model id, and the config
    carries the API key the server requires. The newest record wins.
    """
    found = _candidates()
    return found[0] if found else {'endpoint': '', 'model': '', 'key': '', 'source': ''}


def _handoff_ready(info):
    """True when a discovered record has endpoint, model and key and answers /health with ok."""
    if not (info.get('endpoint') and info.get('model') and info.get('key')):
        return False
    try:
        health = requests.get(info['endpoint'].rsplit('/v1', 1)[0] + '/health', timeout=(3, 8)).json()
        return health.get('status') == 'ok'
    except Exception:
        return False


def _current_llm():
    import app
    return app.llm


def _llm_state():
    llm = _current_llm()
    provider = getattr(llm, 'provider', '')
    if provider in ('ollama', 'gemini'):
        model = getattr(llm, 'gemini_model', '')
        key = getattr(llm, 'gemini_api_key', '')
    else:
        # Cloud providers keep their own model and key. gemini_model is always set (default
        # gemini-flash-latest), so reading it first would restore a cloud provider with the
        # wrong model and, when a Gemini key exists, the wrong key.
        model = getattr(llm, 'cloud_model', '')
        key = getattr(llm, 'cloud_api_key', '')
    return {'provider': provider, 'model': model, 'key': key,
            'endpoint': getattr(llm, 'cloud_endpoint', ''),
            'vision': getattr(llm, 'cloud_vision', False)}


def connected():
    """True while chat is routed onto Strata's model, i.e. the GPU hand-off is in effect."""
    try:
        return bool(_connected and _info.get('chat')) and getattr(_current_llm(), 'provider', '') == 'strata'
    except Exception:
        return False


def _restore(state):
    llm = _current_llm()
    if state['provider'] in ('ollama', 'gemini'):
        llm.configure_provider(state['provider'], state['model'], state['key'])
    else:
        llm.configure_cloud(state['provider'], state['model'], state['key'], state['endpoint'], state['vision'])


def _save_flag(flag):
    """Remember the hand-off across restarts so startup can reconnect when Strata is running."""
    try:
        from app import save_settings
        save_settings({'strata_connected': bool(flag)})
    except Exception:
        pass


def _refresh_agent_planners():
    """Point stored task planners at the live model after a provider change.

    A pending action reviewed against the old planner still fails its planner-identity check and
    must be proposed again; a ready task uses the new model on its next plan instead of the
    provider that was just switched away from.
    """
    try:
        from agent_runtime import runtime
        runtime.refresh_planners(_current_llm())
    except Exception:
        pass


def status():
    running = running_processes()
    live = connected()
    return {'running': bool(running), 'processes': running,
            'connected': live, 'endpoint': _info.get('endpoint', ''),
            'model': _info.get('model', ''), 'chat_on_strata': live,
            'note': 'Strata runs with its own model; connecting releases Sakura local models '
                    'first and moves chat onto Strata\'s model.'}


def connect():
    """Hand the GPU to Strata, route chat onto its model, and report. Never fatal.

    Local models are released only after a reachable, keyed Strata server is confirmed: a
    connect that cannot hand off must leave the local model and ComfyUI exactly as they were.
    """
    running = bool(running_processes())
    if comfy_tools.busy():
        # ComfyUI and Strata both want the GPU; only one of them can hold it at a time.
        # Refuse before touching anything so the local model and ComfyUI's render stay as they are.
        return {'ok': False, 'strata_running': running, 'released': [],
                'chat_handoff': False, 'chat_on_strata': False, 'endpoint': '', 'model': '',
                'message': 'ComfyUI is rendering right now, and ComfyUI and Strata cannot both hold '
                           'the GPU. Wait for the render to finish (or stop ComfyUI), then connect Strata.'}
    info = discover()
    handoff = _handoff_ready(info)
    if not handoff:
        # A stale record can sort first; try the remaining Strata records before giving up.
        for other in _candidates():
            if other.get('source') == info.get('source'):
                continue
            if _handoff_ready(other):
                info, handoff = other, True
                break
    global _connected, _previous, _info
    if not handoff:
        restored = ''
        try:
            if getattr(_current_llm(), 'provider', '') == 'strata':
                # Chat is still routed to a Strata that no longer answers; put the previous
                # provider back instead of reporting "not connected" while every turn fails.
                if _previous:
                    _restore(_previous)
                    restored = ' The previous provider (%s) was restored.' % _previous.get('provider', '')
                _previous = None
                _save_flag(False)
                _refresh_agent_planners()
        except Exception:
            pass
        _info = dict(info)
        _info['chat'] = False
        _connected = False
        message = ('Strata is running, but its chat API is not reachable or keyless; '
                   'Sakura local models were left alone.' if running else
                   'Strata is not running yet; Sakura local models were left alone.') + restored
        return {'ok': True, 'strata_running': running, 'released': [],
                'chat_handoff': False, 'chat_on_strata': False, 'endpoint': info['endpoint'],
                'model': info['model'], 'message': message}
    moved = comfy_tools.release_local_models()
    try:
        url = comfy_tools.base_url('')
        released = comfy_tools.release(url)
        moved.append('comfy released its cache' if released.get('ok')
                     else 'comfy held nothing: ' + str(released.get('message', '')))
    except Exception as error:
        moved.append('comfy release skipped (' + ' '.join(str(error).split())[:120] + ')')
    # Connecting again while already on Strata must not snapshot the Strata state as the
    # thing to restore, or disconnect would leave chat on Strata instead of the original provider.
    if _previous is None or getattr(_current_llm(), 'provider', '') != 'strata':
        _previous = _llm_state()
    try:
        # Persisting the key is only needed for a later restart; a locked credential store must
        # not abort a hand-off that already owns the GPU.
        from credentials import set_cloud_key
        set_cloud_key('strata', info['key'], info['endpoint'])
    except Exception:
        pass
    _current_llm().configure_cloud('strata', info['model'], info['key'], info['endpoint'], True)
    _info = dict(info)
    _info['chat'] = True
    _connected = True
    _save_flag(True)
    _refresh_agent_planners()
    message = ("Strata is running; Sakura local models were released and chat now runs on "
               "Strata's model (%s)." % info['model'])
    return {'ok': True, 'strata_running': True, 'released': moved,
            'chat_handoff': True, 'chat_on_strata': True, 'endpoint': info['endpoint'],
            'model': info['model'], 'message': message}


def disconnect():
    """Route chat back to the provider it used before connecting."""
    global _connected, _previous
    if _previous:
        try:
            _restore(_previous)
        except Exception:
            pass
    _previous = None
    _connected = False
    _info['chat'] = False
    _save_flag(False)
    _refresh_agent_planners()
    return {'ok': True, 'connected': False}