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


def discover():
    """Find Strata's serving endpoint, model and key from its own records.

    The desktop app writes one JSON per child process under %LOCALAPPDATA%\\Strata\\procs.
    The 'server' record names the port, the host, its ready file and its instance
    config; the ready file carries the live api_url and model id, and the config
    carries the API key the server requires.
    """
    info = {'endpoint': '', 'model': '', 'key': '', 'source': ''}
    records = sorted(Path(PROCS_DIR).glob('*.json')) if Path(PROCS_DIR).exists() else []
    for record in records:
        try:
            data = json.loads(record.read_text(encoding='utf-8'))
        except Exception:
            continue
        if data.get('role') != 'server':
            continue
        info['source'] = str(record)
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
        break
    if info['endpoint'] and not info['endpoint'].endswith('/v1'):
        info['endpoint'] = info['endpoint'].rstrip('/') + '/v1'
    return info


def _current_llm():
    import app
    return app.llm


def _llm_state():
    llm = _current_llm()
    return {'provider': getattr(llm, 'provider', ''),
            'model': getattr(llm, 'gemini_model', '') or getattr(llm, 'cloud_model', ''),
            'key': getattr(llm, 'gemini_api_key', '') or getattr(llm, 'cloud_api_key', ''),
            'endpoint': getattr(llm, 'cloud_endpoint', ''),
            'vision': getattr(llm, 'cloud_vision', False)}


def _restore(state):
    llm = _current_llm()
    if state['provider'] in ('ollama', 'gemini'):
        llm.configure_provider(state['provider'], state['model'], state['key'])
    else:
        llm.configure_cloud(state['provider'], state['model'], state['key'], state['endpoint'], state['vision'])


def status():
    return {'running': bool(running_processes()), 'processes': running_processes(),
            'connected': _connected, 'endpoint': _info.get('endpoint', ''),
            'model': _info.get('model', ''), 'chat_on_strata': bool(_info.get('chat')),
            'note': 'Strata runs with its own model; connecting releases Sakura local models '
                    'first and moves chat onto Strata\'s model.'}


def connect():
    """Hand the GPU to Strata, route chat onto its model, and report. Never fatal."""
    moved = comfy_tools.release_local_models()
    try:
        url = comfy_tools.base_url('')
        released = comfy_tools.release(url)
        moved.append('comfy released its cache' if released.get('ok')
                     else 'comfy held nothing: ' + str(released.get('message', '')))
    except Exception as error:
        moved.append('comfy release skipped (' + ' '.join(str(error).split())[:120] + ')')
    info = discover()
    handoff = False
    if info['endpoint'] and info['model'] and info['key']:
        try:
            health = requests.get(info['endpoint'].rsplit('/v1', 1)[0] + '/health',
                                  timeout=(3, 8)).json()
            handoff = health.get('status') == 'ok'
        except Exception:
            handoff = False
    global _connected, _previous, _info
    _info = dict(info)
    _info['chat'] = handoff
    _connected = bool(running_processes())
    if handoff:
        _previous = _llm_state()
        from credentials import set_cloud_key
        set_cloud_key('strata', info['key'], info['endpoint'])
        _current_llm().configure_cloud('strata', info['model'], info['key'], info['endpoint'], True)
        message = ("Strata is running; Sakura local models were released and chat now runs on "
                   "Strata's model (%s)." % info['model'])
    elif _connected:
        message = ('Strata is running, but its chat API is not reachable or keyless; '
                   'Sakura local models were released.')
    else:
        message = 'Strata is not running yet; Sakura local models were released anyway.'
    return {'ok': True, 'strata_running': _connected, 'released': moved,
            'chat_handoff': handoff, 'endpoint': info['endpoint'],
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
    return {'ok': True, 'connected': False}