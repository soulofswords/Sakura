"""Draw one image with the ComfyUI installation already on this computer.

ComfyUI holds the GPU in a different process from Sakura's language model, and a 12 GB card
cannot keep both resident, so a generation asks the local model to step aside first and hands
the card back afterwards. The step is never auto-approved: it costs minutes of the user's GPU,
writes a file, and the exact prompt, size and checkpoint are shown for review before queueing.
Only a loopback ComfyUI address is accepted, because ComfyUI has no authentication of its own.
"""
import json
import os
import hashlib
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

DEFAULT_PORT = 8188
DEFAULT_BASE_URL = 'http://127.0.0.1:%d' % DEFAULT_PORT
LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1'}
MIN_TIMEOUT_SECONDS = 60
MAX_TIMEOUT_SECONDS = 1800
DEFAULT_TIMEOUT_SECONDS = 900
MIN_DIMENSION = 512
MAX_DIMENSION = 1536
DIMENSION_STEP = 8
MIN_STEPS = 4
MAX_STEPS = 60
MAX_BATCH = 4
MAX_PROMPT = 1200
MAX_NEGATIVE = 800
POLL_SECONDS = 0.5
SAMPLERS = ('euler', 'euler_ancestral', 'dpm_2', 'dpm_2_ancestral', 'lcm', 'heun', 'heunpp2', 'dpm_fast',
            'dpm_adaptive', 'dpmpp_2s_ancestral', 'dpmpp_sde', 'dpmpp_sde_gpu', 'dpmpp_2m', 'dpmpp_2m_sde',
            'dpmpp_2m_sde_gpu', 'dpmpp_3m_sde', 'dpmpp_3m_sde_gpu', 'ddim', 'uni_pc', 'uni_pc_bh2')
SCHEDULERS = ('normal', 'karras', 'exponential', 'sgm_uniform', 'simple', 'ddim_uniform', 'beta')


class ComfyError(ValueError):
    pass


def base_url(value=''):
    """A loopable http address for ComfyUI, or a refusal. Remote hosts are never tried."""
    import os
    candidate = str(value or os.environ.get('SAKURA_COMFY_URL') or DEFAULT_BASE_URL).strip()
    parsed = urlparse(candidate if '://' in candidate else 'http://' + candidate)
    if parsed.scheme != 'http':
        raise ComfyError('ComfyUI must be reached over plain http on this computer.')
    if (parsed.hostname or '') not in LOOPBACK_HOSTS:
        raise ComfyError('Only a ComfyUI on 127.0.0.1 or localhost is allowed, because ComfyUI has no login of its own.')
    return '%s://%s' % (parsed.scheme, parsed.netloc)


def _get(url, path, timeout=(3, 15)):
    try:
        answer = requests.get(url + path, timeout=timeout,allow_redirects=False,proxies={'http':'','https':'','all':''})
    except requests.ConnectionError:
        raise ComfyError('Nothing is answering at %s. Start ComfyUI with comfy.start.' % (url + path)) from None
    except requests.Timeout:
        raise ComfyError('ComfyUI at %s did not answer in time.' % url) from None
    if answer.status_code >= 300:
        raise ComfyError('ComfyUI answered %d at %s.' % (answer.status_code, path))
    return answer


def timeout_seconds(value):
    """How long Sakura is willing to wait for one generation."""
    if value is None:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        requested = int(value)
    except (TypeError, ValueError):
        raise ComfyError('Give the waiting time in whole seconds.') from None
    return min(max(requested, MIN_TIMEOUT_SECONDS), MAX_TIMEOUT_SECONDS)


def status(value=''):
    """Whether a ComfyUI server answers, and what it reports about the GPU."""
    url = base_url(value)
    answer = _get(url, '/system_stats', timeout=(2, 6)).json()
    system = answer.get('system', {})
    devices = [{'name': str(item.get('name', '')), 'vram_total': int(item.get('vram_total', 0)),
                'vram_free': int(item.get('vram_free', 0))} for item in answer.get('devices', [])]
    return {'reachable': True, 'url': url, 'comfyui': system.get('comfyui_version', ''),
            'python': system.get('python_version', ''), 'ram_total_gb': round(int(system.get('ram_total', 0)) / 1e9, 1),
            'ram_free_gb': round(int(system.get('ram_free', 0)) / 1e9, 1), 'gpu': devices}


def release(value=''):
    """Request cache unloading while idle; acknowledgement is not measured VRAM recovery."""
    url=base_url(value)
    queued=_get(url,'/queue').json()
    if not isinstance(queued,dict) or 'queue_running' not in queued or 'queue_pending' not in queued:
        raise ComfyError('ComfyUI did not report its queue; GPU release was not requested.')
    if queued['queue_running'] or queued['queue_pending']:
        raise ComfyError('ComfyUI has running or pending jobs. Wait until its queue is empty.')
    try:
        response=requests.post(url+'/free',json={'unload_models':True,'free_memory':True},
                               timeout=(3,15),allow_redirects=False,proxies={'http':'','https':'','all':''})
        if not 200<=response.status_code<300:
            raise ComfyError('ComfyUI rejected the GPU release request (HTTP %s).'%response.status_code)
    except requests.RequestException:
        raise ComfyError('ComfyUI could not acknowledge GPU release. Check its status.') from None
    return {'ok':True,'requested':True,'url':url,
            'message':'ComfyUI accepted a model-unload and memory-release request. Check GPU usage to confirm reclamation.'}

def busy(value=''):
    """True while ComfyUI has running or queued jobs, so it owns the GPU until they finish.

    Reads the live queue rather than remembering a flag: a crashed run, a restart or a job
    cancelled inside ComfyUI's own window all release the hold without telling Sakura.
    """
    try:
        url = base_url(value)
        # A refused localhost connection can take seconds on Windows.
        # Keep the full read budget once a local renderer answers.
        queued = _get(url, '/queue', timeout=(0.08, 4)).json()
    except (ComfyError, requests.RequestException, ValueError, TypeError, AttributeError):
        return False
    if not isinstance(queued, dict):
        return False
    return bool(queued.get('queue_running') or queued.get('queue_pending'))


def checkpoints(value=''):
    """Checkpoint names ComfyUI can load, exactly as it lists them."""
    url = base_url(value)
    info = _get(url, '/object_info/CheckpointLoaderSimple').json()
    options = info.get('CheckpointLoaderSimple', {}).get('input', {}).get('required', {}).get('ckpt_name', [[]])[0]
    return [str(item) for item in options]


def release_local_models():
    """Best-effort hand of the GPU to ComfyUI; never fatal, and always reported.

    Ollama is asked what it actually has resident rather than being told to drop the model the
    settings name, because the settings can lag behind what a conversation just loaded.
    """
    moved = []
    try:
        from config import OLLAMA_BASE_URL
        loaded = requests.get(OLLAMA_BASE_URL + '/api/ps', timeout=(3, 10)).json().get('models', [])
        names = [str(item.get('name', '')) for item in loaded if item.get('name')]
        for name in names:
            requests.post(OLLAMA_BASE_URL + '/api/generate', json={'model': name, 'keep_alive': 0, 'stream': False},
                          timeout=(3, 120))
        moved.append('ollama released ' + ', '.join(names) if names else 'ollama held nothing on the GPU')
    except requests.ConnectionError:
        moved.append('ollama is not running')
    except Exception as error:
        moved.append('ollama still holds the GPU (%s)' % _reason(error))
    try:
        from agent_local_ai import local_ai
        resident = local_ai.loaded
        local_ai.unload()
        moved.append('sakura-native %s unloaded' % resident if resident else 'sakura-native held nothing on the GPU')
    except Exception as error:
        moved.append('sakura-native still holds the GPU (%s)' % _reason(error))
    return moved


def _reason(error):
    return ' '.join(str(error).split())[:120] or type(error).__name__


def plan(prompt='', negative='', width=1024, height=1024, steps=28, cfg=6.0, sampler='dpmpp_2m',
         scheduler='karras', seed=None, batch=1, checkpoint=''):
    """The exact generation as it will be queued, or a refusal naming the bad argument."""
    text = str(prompt or '').strip()
    if not text:
        raise ComfyError('Describe the image you want.')
    if len(text) > MAX_PROMPT:
        raise ComfyError('The prompt is %d characters; keep it under %d.' % (len(text), MAX_PROMPT))
    bad = str(negative or '').strip()[:MAX_NEGATIVE]
    for name, value, low, high in (('width', width, MIN_DIMENSION, MAX_DIMENSION), ('height', height, MIN_DIMENSION, MAX_DIMENSION)):
        try:
            side = int(value)
        except (TypeError, ValueError):
            raise ComfyError('%s must be a whole number of pixels.' % name) from None
        if not low <= side <= high or side % DIMENSION_STEP:
            raise ComfyError('%s must be between %d and %d and a multiple of %d.' % (name, low, high, DIMENSION_STEP))
    try:
        count = int(batch)
    except (TypeError, ValueError):
        raise ComfyError('batch must be a whole number.') from None
    if not 1 <= count <= MAX_BATCH:
        raise ComfyError('Ask for between 1 and %d images at a time.' % MAX_BATCH)
    steps = min(max(int(steps), MIN_STEPS), MAX_STEPS)
    cfg = min(max(float(cfg), 1.0), 15.0)
    if str(sampler) not in SAMPLERS:
        raise ComfyError('Sampler %r is not one ComfyUI offers here.' % sampler)
    if str(scheduler) not in SCHEDULERS:
        raise ComfyError('Scheduler %r is not one ComfyUI offers here.' % scheduler)
    chosen = int(seed) % (2 ** 64) if seed is not None else int(time.time() * 1000) % (2 ** 63)
    return {'prompt': text, 'negative': bad, 'width': int(width), 'height': int(height), 'steps': steps,
            'cfg': cfg, 'sampler': str(sampler), 'scheduler': str(scheduler), 'seed': chosen, 'batch': count,
            'checkpoint': str(checkpoint or '')}


def graph(spec, prefix='sakura'):
    """A stock-node SDXL workflow, so no custom node has to be installed for this to run."""
    loader = {'class_type': 'CheckpointLoaderSimple', '_meta': {'title': 'Checkpoint'}, 'inputs': {'ckpt_name': spec['checkpoint']}}
    return {
        '1': loader,
        '2': {'class_type': 'CLIPTextEncode', '_meta': {'title': 'Prompt'}, 'inputs': {'text': spec['prompt'], 'clip': ['1', 1]}},
        '3': {'class_type': 'CLIPTextEncode', '_meta': {'title': 'Negative'}, 'inputs': {'text': spec['negative'], 'clip': ['1', 1]}},
        '4': {'class_type': 'EmptyLatentImage', '_meta': {'title': 'Size'},
              'inputs': {'width': spec['width'], 'height': spec['height'], 'batch_size': spec['batch']}},
        '5': {'class_type': 'KSampler', '_meta': {'title': 'Sample'},
              'inputs': {'model': ['1', 0], 'positive': ['2', 0], 'negative': ['3', 0], 'latent_image': ['4', 0],
                         'seed': spec['seed'], 'steps': spec['steps'], 'cfg': spec['cfg'], 'sampler_name': spec['sampler'],
                         'scheduler': spec['scheduler'], 'denoise': 1.0}},
        '6': {'class_type': 'VAEDecode', '_meta': {'title': 'Decode'}, 'inputs': {'samples': ['5', 0], 'vae': ['1', 2]}},
        '7': {'class_type': 'SaveImage', '_meta': {'title': 'Save'}, 'inputs': {'images': ['6', 0], 'filename_prefix': prefix}},
    }


WORKFLOW_LIMIT = 40
WORKFLOW_MAX_BYTES = 4_000_000
STOPWORDS = frozenset('''a an the of for and or with on in to from me my your it this that is are be please some
one two draw make create generate render image picture photo artwork illustration logo icon poster banner wallpaper
thumbnail background style quality best master highest very more most'''.split())


def workflow_folder():
    """Where ComfyUI keeps the workflows its own browser tab saved, on the install found here."""
    for root in installed_roots():
        folder = Path(root) / 'ComfyUI' / 'user' / 'default' / 'workflows'
        if folder.is_dir():
            return folder
    return None


def workflow_files():
    folder = workflow_folder()
    if not folder:
        return []
    return sorted([path for path in folder.rglob('*.json') if path.is_file()],
                  key=lambda path: str(path).lower())[:WORKFLOW_LIMIT]


def _api_graph(path):
    """One saved file as the graph /prompt needs it, or a refusal naming that file.

    A workflow written by Ctrl+S holds node positions and link ids, which the API cannot run, so the
    refusal says which menu item exports the runnable form instead of queueing a job that must fail.
    """
    path = Path(path)
    if path.stat().st_size > WORKFLOW_MAX_BYTES:
        raise ComfyError('%s is bigger than %d MB.' % (path.name, WORKFLOW_MAX_BYTES // 1_000_000))
    try:
        body = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as error:
        raise ComfyError('%s is not readable JSON: %s' % (path.name, _reason(error))) from None
    if isinstance(body, dict) and isinstance(body.get('nodes'), list):
        raise ComfyError('%s was saved from the ComfyUI interface, which its API cannot run. In that tab choose '
                         'Workflow, then "Export (API)", and save it into %s.' % (path.name, workflow_folder()))
    if not isinstance(body, dict) or not body or not all(isinstance(node, dict) and str(node.get('class_type', ''))
                                                         for node in body.values()):
        raise ComfyError('%s is not a ComfyUI workflow: its nodes carry no class_type.' % path.name)
    return body


def _slot(body, ref):
    """The node a conditioning link points at, when that node holds editable text."""
    node = body.get(str(ref[0])) if isinstance(ref, (list, tuple)) and ref else None
    return str(ref[0]) if isinstance(node, dict) and isinstance(node.get('inputs', {}).get('text'), str) else ''


def _holds(body, word):
    return any(word in str(node.get('class_type', '')) for node in body.values() if isinstance(node, dict))


def analyze(body, name=''):
    """What this workflow can be asked to do, read from how its nodes are wired.

    Class names are not trusted: this PC runs custom nodes Sakura has never seen, so a sampler is
    any node whose conditioning input is a link, a prompt slot is the node that link points at when
    it holds editable text, and a size slot is any node carrying its own width and height numbers.
    """
    positive, negative, samplers, sizes, loaders, saves, videos, checkpoints = [], [], [], [], [], [], [], []
    titles = []
    for identifier, node in body.items():
        inputs = node.get('inputs') if isinstance(node, dict) else None
        if not isinstance(inputs, dict):
            continue
        kind = str(node.get('class_type', ''))
        for key, bucket in (('positive', positive), ('negative', negative)):
            if isinstance(inputs.get(key), (list, tuple)):
                if identifier not in samplers:
                    samplers.append(identifier)
                slot = _slot(body, inputs[key])
                if slot and slot not in bucket:
                    bucket.append(slot)
        if isinstance(inputs.get('width'), int) and isinstance(inputs.get('height'), int):
            sizes.append(identifier)
        if isinstance(inputs.get('ckpt_name'), str):
            checkpoints.append(inputs['ckpt_name'])
        if kind.startswith('Load') and ('Image' in kind or 'Video' in kind):
            loaders.append(identifier)
        if 'SaveImage' in kind:
            saves.append(identifier)
        if 'Video' in kind and ('Combine' in kind or 'Save' in kind or 'Create' in kind):
            videos.append(identifier)
        if isinstance(node.get('_meta'), dict) and node['_meta'].get('title'):
            titles.append(str(node['_meta']['title']))
    upscale = _holds(body, 'Upscale') or _holds(body, 'SeedVR')
    purpose = ('video' if videos and not saves else 'inpaint' if _holds(body, 'Inpaint') or _holds(body, 'NoiseMask')
               else 'controlnet' if _holds(body, 'ControlNet') else 'upscale' if upscale and not positive
               else 'img2img' if loaders and positive else 'txt2img')
    return {'name': str(name), 'purpose': purpose, 'nodes': len(body),
            'slots': {'positive': positive, 'negative': negative, 'sampler': sorted(samplers),
                      'size': sorted(sizes)},
            'checkpoints': sorted(set(checkpoints)), 'needs_input': sorted(set(loaders)),
            'outputs': sorted(set(saves)), 'titles': titles[:12],
            'saved_prompt': str(body[positive[0]]['inputs']['text'])[:200] if positive else '',
            'usable': purpose == 'txt2img' and bool(positive) and bool(saves) and not loaders}


def workflows():
    """Every workflow saved in this ComfyUI, analysed, with the reason any of them cannot run."""
    found = []
    for path in workflow_files():
        try:
            entry = analyze(_api_graph(path), Path(path).stem)
        except ComfyError as error:
            entry = {'name': Path(path).stem, 'purpose': 'unreadable', 'usable': False, 'problem': str(error),
                     'slots': {'positive': [], 'negative': [], 'sampler': [], 'size': []}, 'needs_input': [],
                     'checkpoints': [], 'outputs': [], 'titles': [], 'saved_prompt': '', 'nodes': 0}
        entry['path'] = str(path)
        found.append(entry)
    return found


def pick(request, found):
    """The saved workflow whose name, node titles and own prompt best match the words asked for."""
    wanted = _words(request)
    best, score = None, 0
    for entry in found:
        if not entry['usable']:
            continue
        overlap = len(wanted & _words(' '.join([entry['name']] + entry['titles'] + [entry['saved_prompt']])))
        if overlap > score:
            best, score = entry, overlap
    if best is None:
        ready = [entry for entry in found if entry['usable']]
        best = ready[0] if len(ready) == 1 else None
    return best


def _words(text):
    return {item for item in re.findall('[a-z0-9]+', str(text).lower()) if len(item) > 2 and item not in STOPWORDS}


def dispatch(named, spec, found, available, overrides=None):
    """The workflow that should answer this request, with the request written into its slots.

    None means nothing saved here fits, so the caller runs Sakura's own stock graph. The point of
    calling a specific workflow is the recipe saved in it, so the words and the seed always go in,
    the size and step count only when this turn named them, and a checkpoint this ComfyUI cannot
    load is swapped for one it can.
    """
    wanted = str(named or '').strip()
    if wanted:
        entry = next((item for item in found if item['name'].lower() == wanted.lower()), None)
        if entry is None:
            raise ComfyError('ComfyUI has no saved workflow called %s. It has %s.'
                             % (wanted, ', '.join(item['name'] for item in found) or 'none at all'))
        if not entry['usable']:
            raise ComfyError('%s is a %s workflow%s, so Sakura cannot run it from words alone. Open it in '
                             'ComfyUI itself.' % (entry['name'], entry['purpose'],
                             ' and loads an input file first' if entry['needs_input'] else
                             ' and ends in a video' if entry['purpose'] == 'video' else ''))
    else:
        entry = pick(spec['prompt'], found)
    if entry is None:
        return None
    graph = _api_graph(entry['path'])
    notes = ['your words went into its prompt box']
    positive = entry['slots']['positive']
    # Some workflows wire one text box to both conditioning inputs; the request wins there, or the
    # negative would overwrite the very prompt it is supposed to qualify.
    negative = [slot for slot in entry['slots']['negative'] if slot not in positive]
    for slot in positive:
        graph[slot]['inputs']['text'] = spec['prompt']
    for slot in negative:
        graph[slot]['inputs']['text'] = spec['negative']
    settings = {'prompt': spec['prompt'], 'negative': spec['negative'] if negative else None,
                'seed': None, 'width': None, 'height': None, 'batch': None, 'steps': None, 'cfg': None,
                'sampler': None, 'scheduler': None, 'checkpoint': None}
    if spec['negative'] and not negative:
        notes.append('it has no negative box of its own, so the negative was not used')
    for identifier in entry['slots']['sampler']:
        inputs = graph[identifier]['inputs']
        if isinstance(inputs.get('seed'), int):
            inputs['seed'] = spec['seed']
            settings['seed'] = spec['seed']
        for key in ('steps', 'cfg', 'sampler_name', 'scheduler'):
            if inputs.get(key) is not None:
                settings[{'sampler_name': 'sampler'}.get(key, key)] = inputs[key]
    if settings['seed'] is None:
        notes.append('it drives its own seed, so this exact picture is not replayable')
    sized = False
    for identifier in entry['slots']['size']:
        inputs = graph[identifier]['inputs']
        for key in ('width', 'height'):
            if overrides and overrides.get(key) is not None:
                inputs[key] = overrides[key]
                sized = True
            if isinstance(inputs.get(key), int):
                settings[key] = inputs[key]
        for key in ('batch_size', 'batch'):
            if overrides and overrides.get('batch') is not None and key in inputs:
                inputs[key] = overrides['batch']
                sized = True
            if isinstance(inputs.get(key), int):
                settings['batch'] = inputs[key]
    if sized:
        notes.append('the size you asked for replaced the one it was saved with')
    if overrides and overrides.get('steps') is not None:
        stepped = False
        for identifier in entry['slots']['sampler']:
            if 'steps' in graph[identifier]['inputs']:
                graph[identifier]['inputs']['steps'] = overrides['steps']
                settings['steps'] = overrides['steps']
                stepped = True
        if stepped:
            notes.append('the step count you asked for replaced the one it was saved with')
    for identifier, node in graph.items():
        inputs = node.get('inputs') if isinstance(node, dict) else None
        if isinstance(inputs, dict) and isinstance(inputs.get('ckpt_name'), str):
            if inputs['ckpt_name'] not in available:
                notes.append('its checkpoint %s is not on this ComfyUI, so it runs on %s instead'
                             % (inputs['ckpt_name'], spec['checkpoint']))
                inputs['ckpt_name'] = spec['checkpoint']
            settings['checkpoint'] = inputs['ckpt_name']
    # A field the card cannot read from the graph is one the workflow keeps to itself; naming that
    # beats showing the number Sakura would have used on its own stock graph.
    for key in ('width', 'height', 'batch', 'steps', 'cfg', 'sampler', 'scheduler', 'seed', 'negative', 'checkpoint'):
        if settings[key] is None:
            settings[key] = 'left as the workflow saved it'
    return {'name': entry['name'], 'path': entry['path'], 'purpose': entry['purpose'], 'graph': graph,
            'notes': notes, 'settings': settings}


def queue(value, workflow):
    """Send one workflow and return its prompt id; ComfyUI validates before it accepts."""
    from strata_bridge import connected as strata_connected
    if strata_connected():
        raise ComfyError('Strata is connected and holds the GPU. Disconnect Strata before drawing with ComfyUI.')
    url = base_url(value)
    try:
        answer = requests.post(url + '/prompt', json={'prompt': workflow}, timeout=(5, 60),allow_redirects=False,proxies={'http':'','https':'','all':''})
    except requests.ConnectionError:
        raise ComfyError('Nothing is answering at %s. Start ComfyUI with comfy.start.' % url) from None
    except requests.Timeout:
        raise ComfyError('ComfyUI did not accept the workflow in time.') from None
    body = {}
    try:
        body = answer.json()
    except ValueError:
        pass
    if answer.status_code == 400:
        error = body.get('error') or {}
        raise ComfyError('ComfyUI rejected this workflow: %s %s' % (error.get('message', 'invalid prompt'),
                                                                    str(error.get('details', ''))[:300]))
    if answer.status_code >= 300:
        raise ComfyError('ComfyUI answered %d.' % answer.status_code)
    return url, str(body.get('prompt_id', '')), int(body.get('number', 0))


def await_image(url, prompt_id, budget, cancel_event=None):
    """Poll one queued workflow until it writes its images, then fetch the bytes."""
    deadline = time.time() + budget
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise ComfyError('Cancelled before ComfyUI finished this image.')
        if time.time() > deadline:
            raise ComfyError('ComfyUI was still working after %d seconds, so Sakura stopped waiting. '
                             'The image may still finish in ComfyUI; raise timeout_seconds or ask for fewer pixels.' % budget)
        history = _get(url, '/history/' + prompt_id, timeout=(3, 20)).json()
        entry = history.get(prompt_id) if isinstance(history, dict) else None
        if entry is not None:
            outputs = entry.get('outputs') if isinstance(entry.get('outputs'), dict) else {}
            records = [image for node in outputs.values() if isinstance(node, dict)
                       for image in node.get('images', []) if isinstance(image, dict)]
            if records:
                return records
            status = entry.get('status') or {}
            if str(status.get('status_str', '')) == 'error':
                raise ComfyError('ComfyUI reported an error for this image: %s' % str(json.dumps(status)[:600]))
        time.sleep(POLL_SECONDS)


def fetch(url, record, target):
    """Download one finished image into the task workspace; existing files are never replaced."""
    path = Path(target)
    if path.exists():
        raise ComfyError('%s already exists. Name a new file for this image.' % path)
    answer = requests.get(url + '/view', params={'filename': record.get('filename', ''),
                                                 'subfolder': record.get('subfolder', ''),
                                                 'type': record.get('type', 'output')}, timeout=(5, 120),allow_redirects=False,proxies={'http':'','https':'','all':''})
    if answer.status_code >= 300:
        raise ComfyError('ComfyUI could not serve the finished image (HTTP %d).' % answer.status_code)
    if not answer.content:
        raise ComfyError('ComfyUI served an empty file.')
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.part')
    temporary.write_bytes(answer.content)
    temporary.replace(path)
    return {'path': str(path), 'bytes': len(answer.content), 'comfy_name': str(record.get('filename', ''))}


def server_port(value=''):
    """The port the reviewed ComfyUI address names, so a start lines up with the read."""
    return urlparse(base_url(value)).port or DEFAULT_PORT


def launch_command(root, value=''):
    """The portable install's own interpreter and entry point, started headless.

    The leading call operator is required because Sakura hands this string to PowerShell,
    which reads a statement that starts with a quoted path as an expression, not a command.
    --windows-standalone-build is left off on purpose: it auto-opens ComfyUI's own web UI in the
    user's browser, while a Sakura task only wants the API on this machine's loopback address. That
    address is named instead of trusted to a default, because ComfyUI has no login of its own.
    """
    root = Path(str(root)).expanduser()
    python = root / 'python_embeded' / 'python.exe'
    main = root / 'ComfyUI' / 'main.py'
    if not python.is_file() or not main.is_file():
        raise ComfyError('%s is not a ComfyUI portable folder: it needs python_embeded/python.exe and ComfyUI/main.py.' % root)
    # The portable's own fp16 bat enables the fp16_accumulation performance feature; when this
    # install ships that bat, Sakura launches the same interpreter with the same feature instead
    # of running the bat verbatim, because the bat also opens ComfyUI's web UI and pauses.
    fp16 = (root / 'run_nvidia_gpu_fast_fp16_accumulation.bat').is_file()
    flags = ' --fast fp16_accumulation' if fp16 else ''
    return {'cwd': str(root),
            'command': '& "%s" -s "%s"%s --listen 127.0.0.1 --port %d' % (python, main, flags, server_port(value)),
            'note': 'ComfyUI holds the GPU while it runs. First generation loads the checkpoint and is the slow one.'
            + (' fp16 accumulation is on, the same feature the portable fp16 bat enables.' if fp16 else '')}


def installed_roots():
    """Portable ComfyUI folders this machine actually has, without assuming a drive letter."""
    import os
    candidates = [os.environ.get('SAKURA_COMFY_DIR', ''), default_target(), str(Path(__file__).resolve().parent.parent / PORTABLE_FOLDER)]
    for drive in ('C:\\', 'D:\\', 'E:\\', 'F:\\', 'G:\\'):
        for leaf in (Path('AI') / 'ComfyUI_windows_portable', 'ComfyUI_windows_portable', Path('Programs') / 'ComfyUI'):
            candidates.append(str(Path(drive) / leaf))
    found = []
    for item in candidates:
        if not item:
            continue
        path = Path(item).expanduser()
        if (path / 'python_embeded' / 'python.exe').is_file() and (path / 'ComfyUI' / 'main.py').is_file():
            found.append(str(path.resolve()))
    return list(dict.fromkeys(found))


def available():
    """Whether the image tools can be offered at all on this PC.

    A ComfyUI started from a plain source checkout is invisible here unless SAKURA_COMFY_URL names
    it, because asking that server would mean a network call on every planner pass.
    """
    import os
    if os.environ.get('SAKURA_COMFY_URL', '').strip():
        return True
    roots = installed_roots()
    return bool(roots and next(_models(checkpoint_folder(roots[0])), None))


# The official ComfyUI Windows portable, pinned to one GitHub release so the installer never follows a
# moving link or downloads bytes it cannot check against a declared size. v0.44.0 (2026-11-04) ships a
# single NVIDIA 7z that unpacks to the exact python_embeded/python.exe + ComfyUI/main.py layout this
# module already launches, so no custom node and no extra runtime has to be installed to draw.
PORTABLE_URL = 'https://github.com/Comfy-Org/ComfyUI/releases/download/v0.44.0/ComfyUI_windows_portable_nvidia.7z'
PORTABLE_BYTES = 2054382457
PORTABLE_FOLDER = 'ComfyUI_windows_portable'
MIN_FREE_BYTES = 12_000_000_000
TAR = 'C:/Windows/System32/tar.exe'
# The default checkpoint fetched right behind the portable: the Comfy-Org archive's fp16 SD 1.5,
# pinned to its exact byte count the same way the portable is. It is small (about 2.1 GB) and the
# stock CheckpointLoaderSimple graph loads it, so a fresh install draws without the user choosing
# a model. A checkpoint the user added is always left alone; only an empty folder draws the default.
CHECKPOINT_URL = 'https://huggingface.co/Comfy-Org/stable-diffusion-v1-5-archive/resolve/9cfd069101959ca3828bf9c04a4419870832b74f/v1-5-pruned-emaonly-fp16.safetensors'
CHECKPOINT_BYTES = 2_132_696_762
CHECKPOINT_NAME = 'v1-5-pruned-emaonly-fp16.safetensors'
DOWNLOAD_HASHES = {
    PORTABLE_URL: '7170c2db49c182a81adcc051e80234f99dd891656fb200737f87797876348f96',
    CHECKPOINT_URL: 'e9476a13728cd75d8279f6ec8bad753a66a1957ca375a1464dc63b37db6e3916',
}
CHECKPOINT_MODEL_SUFFIXES = ('.safetensors', '.ckpt', '.pth', '.pt', '.gguf', '.bin', '.pkl')


def default_target():
    base = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local'))
    return str(base / PORTABLE_FOLDER)


def free_bytes(target):
    probe = Path(target).parent
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(str(probe)).free
    except OSError:
        return 0


def checkpoint_folder(root=''):
    """The checkpoints folder of the ComfyUI found on this PC, or the install target when there is none yet."""
    base = Path(root or next(iter(installed_roots()), default_target()))
    return base / 'ComfyUI' / 'models' / 'checkpoints'


def _models(folder):
    for path in folder.rglob('*'):
        if path.suffix.lower() in CHECKPOINT_MODEL_SUFFIXES and path.is_file() and path.stat().st_size:
            yield path.relative_to(folder).as_posix()


def checkpoint_state(root=''):
    """What this install's checkpoints folder already holds, and whether the default is still missing.

    A half-downloaded .download file is not a model and never counts as one; it is the resume point
    of an interrupted fetch.
    """
    folder = checkpoint_folder(root)
    models = sorted(_models(folder))
    partial = folder / (CHECKPOINT_NAME + '.download')
    return {'folder': str(folder), 'models': models, 'default': CHECKPOINT_NAME, 'needed': not models,
            'partial_bytes': partial.stat().st_size if partial.exists() else 0,
            'url': CHECKPOINT_URL, 'bytes': CHECKPOINT_BYTES}


def ensure_checkpoint(root='', on_progress=None, cancel_event=None):
    """Fetch the pinned default checkpoint unless this install already holds a model of its own.

    Bytes stream to a .download file and are renamed only once complete, so a cancelled half never
    poses as a model ComfyUI could try to load, and asking again resumes from the partial file.
    """
    folder = checkpoint_folder(root)
    state = checkpoint_state(root)
    if not state['needed']:
        return {'ok': True, 'already': True, 'models': state['models']}
    final = folder / CHECKPOINT_NAME
    if final.exists():
        raise ComfyError('An empty file already occupies the default checkpoint path. Move it aside and retry.')
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / (CHECKPOINT_NAME + '.download')
    _download(CHECKPOINT_URL, CHECKPOINT_BYTES, part, on_progress, cancel_event)
    models = sorted(_models(folder))
    if models:
        return {'ok': True, 'already': True, 'models': models}
    part.rename(final)
    return {'ok': True, 'already': False, 'path': str(final), 'bytes': CHECKPOINT_BYTES}


def install_plan(target=''):
    """What setting up ComfyUI on this PC would cost, before anything is downloaded.

    Three states: a portable with a checkpoint is done; a portable without one only needs the
    checkpoint; nothing there needs the full install.
    """
    target = str(target or default_target())
    roots = installed_roots()
    if roots:
        target = roots[0]
        state = checkpoint_state(target)
        if not state['needed']:
            return {'already': True, 'roots': roots, 'target': target, 'checkpoint': state,
                    'note': 'A ComfyUI portable with a checkpoint is already on this PC.'}
        free = free_bytes(state["folder"])
        problems = []
        if free < CHECKPOINT_BYTES - min(state['partial_bytes'], CHECKPOINT_BYTES) + 500_000_000:
            problems.append('Only %.1f GB is free near %s; the checkpoint needs about 2.1 GB.' % (free / 1e9, target))
        return {'already': False, 'partial': True, 'roots': roots, 'url': CHECKPOINT_URL,
                'bytes': CHECKPOINT_BYTES, 'target': target, 'checkpoint': state,
                'free_gb': round(free / 1e9, 1), 'ok': not problems, 'problems': problems,
                'note': 'The ComfyUI portable is installed; its default checkpoint (%s) is missing, '
                        'so this only fetches that.' % CHECKPOINT_NAME}
    free = free_bytes(target)
    problems = []
    if os.name != 'nt':
        problems.append('The managed installer is for the Windows portable build.')
    if not Path(TAR).is_file():
        problems.append('Windows tar (bsdtar) was not found, so the .7z could not be unpacked.')
    if free < MIN_FREE_BYTES:
        problems.append('Only %.1f GB is free near %s; this needs about 12 GB.' % (free / 1e9, target))
    return {'already': False, 'url': PORTABLE_URL, 'bytes': PORTABLE_BYTES + CHECKPOINT_BYTES, 'target': target,
            'free_gb': round(free / 1e9, 1), 'ok': not problems, 'problems': problems,
            'checkpoint': checkpoint_state(target),
            'note': 'About 2 GB to download and about 7 GB once unpacked, plus a 2.1 GB default '
                    'checkpoint so it can draw without the user choosing a model.'}


def _download(url, expected, dest, on_progress=None, cancel_event=None):
    """Stream one archive to disk, resuming bytes already there and never passing the declared size.

    The cap is what makes a changed or wrong release link safe: the write stops the moment the
    file outgrows the number pinned in this module, and the oversized file is deleted.
    """
    dest = Path(dest)
    done = dest.stat().st_size if dest.exists() else 0

    if done > expected:
        raise ComfyError('The existing download exceeds the expected size. Move it aside before retrying.')
    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise ComfyError('Cancelled. The download can resume later.')

    def verify():
        digest = hashlib.sha256()
        with dest.open('rb') as data:
            for chunk in iter(lambda: data.read(4 * 1024 * 1024), b''):
                check_cancel()
                digest.update(chunk)
        if digest.hexdigest() != DOWNLOAD_HASHES[url]:
            dest.unlink(missing_ok=True)
            raise ComfyError('Download integrity check failed. Retry to download a fresh copy.')

    check_cancel()
    if done == expected:
        if on_progress:
            on_progress(done, expected)
        return verify()

    def get(start):
        return requests.get(url, stream=True, timeout=(15, 180), proxies={'http': '', 'https': '', 'all': ''},
                            headers={'Range': 'bytes=%d-' % start} if start else {})

    response = get(done)
    if done and (response.status_code != 206 or not response.headers.get('Content-Range', '').startswith('bytes %d-' % done)):
        response.close()
        done = 0
        response = get(0)
    try:
        if not response.ok:
            raise ComfyError('The ComfyUI download failed (HTTP %d).' % response.status_code)
        with dest.open('ab' if done else 'wb') as out:
            for chunk in response.iter_content(1024 * 1024):
                out.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, expected)
                if done > expected:
                    raise ComfyError('The download passed the %d bytes this release declares.' % expected)
                if cancel_event is not None and cancel_event.is_set():
                    raise ComfyError('Cancelled; the partial download stays on disk to resume.')
    except ComfyError:
        if done > expected:
            dest.unlink(missing_ok=True)
        raise
    finally:
        response.close()
    if done != expected:
        raise ComfyError('The download reached %d of %d bytes. Ask again to resume.' % (done, expected))
    verify()


_START_LOCK = threading.Lock()
_INSTALL_LOCK = threading.Lock()
_INSTALL_CANCEL = threading.Event()
_INSTALL = {'phase': 'idle', 'percent': 0.0, 'downloaded_bytes': 0, 'total_bytes': PORTABLE_BYTES,
            'error': '', 'result': None}


def install_report(done, total, phase, error=''):
    with _INSTALL_LOCK:
        _INSTALL.update({'phase': phase, 'percent': round(done * 100 / (total or PORTABLE_BYTES), 1),
                         'downloaded_bytes': done, 'total_bytes': total or PORTABLE_BYTES, 'error': error})


def install_archive_target(target=''):
    """A path outside the install folder that holds at most one download at a time."""
    base = Path(str(target or default_target()))
    return str(base.parent / (PORTABLE_FOLDER + '.7z'))


def install_start(target='', archive='', *, reviewed=None):
    with _START_LOCK:
        return _start_locked(target, archive, reviewed)


def _start_locked(target, archive, reviewed):
    """Begin the download in the background and report it, because it outlasts any one request."""
    state = install_state()
    if state['phase'] in ('downloading', 'unpacking', 'checkpoint'):
        return state
    plan = install_plan(target)
    if plan.get('already'):
        install_report(PORTABLE_BYTES, PORTABLE_BYTES, 'installed')
        return dict(install_state(), roots=plan['roots'],
                    message='A ComfyUI portable with a checkpoint is already on this PC, so nothing was downloaded.')
    if reviewed and any(plan.get(k) != reviewed.get(k) for k in ('target', 'url', 'bytes')):
        raise ComfyError('The installation changed since review. Review the new download before starting.')
    if not plan['ok']:
        install_report(0, PORTABLE_BYTES, 'refused', ' '.join(plan['problems']))
        return dict(install_state(), problems=plan['problems'], plan=plan)
    archive = archive or install_archive_target(plan['target'])
    _INSTALL_CANCEL.clear()
    with _INSTALL_LOCK:
        _INSTALL['result'] = None
    if plan.get('partial'):
        install_report(plan['checkpoint']['partial_bytes'], CHECKPOINT_BYTES, 'checkpoint')
    else:
        install_report(Path(archive).stat().st_size if Path(archive).exists() else 0, PORTABLE_BYTES, 'downloading')
    threading.Thread(target=_install_worker, args=(plan['target'], archive), daemon=True,
                     name='SakuraComfyInstall').start()
    return dict(install_state(), plan=plan, archive=archive)


def _install_worker(target, archive):
    # The worker moves through downloading, unpacking and checkpoint; progress keeps reporting
    # against whichever file the current phase is actually writing.
    current = {'phase': 'downloading'}

    def report(done, total):
        install_report(done, total, current['phase'])

    def phase(name):
        current['phase'] = name
        if name == 'checkpoint':
            install_report(checkpoint_state(target)['partial_bytes'], CHECKPOINT_BYTES, name)
        else:
            install_report(PORTABLE_BYTES, PORTABLE_BYTES, name)

    try:
        result = install(target=target, archive=archive, on_progress=report, on_phase=phase,
                         cancel_event=_INSTALL_CANCEL)
        with _INSTALL_LOCK:
            _INSTALL.update({'phase': 'ready', 'percent': 100.0, 'error': '', 'result': result})
    except (ComfyError, OSError, ValueError, requests.RequestException, subprocess.SubprocessError) as error:
        with _INSTALL_LOCK:
            message = 'Network error. Retry to resume the download.' if isinstance(error, requests.RequestException) else str(error)[:400]
            _INSTALL.update({'phase': 'cancelled' if _INSTALL_CANCEL.is_set() else 'failed', 'error': message})


def install_state():
    with _INSTALL_LOCK:
        return dict(_INSTALL)


def install_cancel():
    """Stop asking for more bytes; what is already down stays on disk to resume from."""
    with _INSTALL_LOCK:
        if _INSTALL['phase'] in ('downloading', 'unpacking', 'checkpoint'):
            _INSTALL_CANCEL.set()
    return install_state()


def _extract(archive, into):
    process = subprocess.run([TAR, '-xf', str(archive), '-C', str(into)], capture_output=True, timeout=1800)
    if process.returncode != 0:
        raise ComfyError('Windows could not unpack the 7z: %s' % process.stderr.decode('utf-8', 'replace')[:300])


def _locate_extracted(staging):
    for folder in [staging / PORTABLE_FOLDER] + [d for d in Path(staging).iterdir() if d.is_dir()]:
        if (folder / 'python_embeded' / 'python.exe').is_file() and (folder / 'ComfyUI' / 'main.py').is_file():
            return folder
    raise ComfyError('The archive held no ComfyUI folder with its own bundled Python.')


def install(target='', on_progress=None, on_phase=None, cancel_event=None, archive=''):
    """Fetch and unpack the official portable into one named folder, over nothing that is there.

    Bytes are capped to the pinned release's declared size, the folder is committed only once it
    provably holds its own interpreter and entry point, and SAKURA_COMFY_DIR is set in-process so the
    image tools find the new install without a restart. The default checkpoint is fetched behind it,
    so a finished install can actually draw; a portable that is already on this PC but holds no
    checkpoint only fetches that, which is how an interrupted setup finishes on the next ask.
    """
    plan = install_plan(target)
    if not plan.get('already') and not plan['ok']:
        raise ComfyError(' '.join(plan['problems']))
    existing = plan.get('roots')
    if existing:
        target = Path(existing[0])
        if not checkpoint_state(str(target))['needed']:
            return {'ok': True, 'already': True, 'roots': existing}
        if on_phase:
            on_phase('checkpoint')
        fetched = ensure_checkpoint(str(target), on_progress, cancel_event)
        return {'ok': True, 'already': True, 'roots': existing, 'checkpoint': fetched,
                'note': 'The portable was already installed; its default checkpoint was fetched.'}
    target = Path(str(target or default_target()))
    if target.name != PORTABLE_FOLDER:
        raise ComfyError('The install folder must be named %s so the archive lines up.' % PORTABLE_FOLDER)
    if target.exists() and any(target.iterdir()):
        raise ComfyError('%s already has files in it; clear it before installing.' % target)
    staging = target.parent / ('.%s.staging-%d' % (PORTABLE_FOLDER, int(time.time())))
    archive = Path(archive or install_archive_target(str(target)))
    archive.parent.mkdir(parents=True, exist_ok=True)
    try:
        staging.mkdir(parents=True, exist_ok=True)
        _download(PORTABLE_URL, PORTABLE_BYTES, archive, on_progress, cancel_event)
        if on_phase:
            on_phase('unpacking')
        _extract(archive, staging)
        _locate_extracted(staging).replace(target)
        archive.unlink(missing_ok=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    os.environ['SAKURA_COMFY_DIR'] = str(target)
    if on_phase:
        on_phase('checkpoint')
    fetched = ensure_checkpoint(str(target), on_progress, cancel_event)
    return {'ok': True, 'already': False, 'path': str(target), 'bytes': PORTABLE_BYTES,
            'archive_removed': True, 'checkpoint': fetched}
