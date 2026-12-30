"""
🌸 Sakura — GUI Backend (FastAPI + Uvicorn)
Run:  python app.py
Opens a browser window with the 3D anime assistant.
"""
import os
import asyncio
import sys
import tempfile
import sqlite3
import uuid
import webbrowser
import mimetypes
import copy
from collections import deque
from pathlib import Path
from contextlib import asynccontextmanager

# Windows registry MIME mappings can identify .mjs as text/plain. ES modules
# and the tracking WASM runtime require their correct browser content types.
mimetypes.add_type('application/javascript', '.mjs')
mimetypes.add_type('application/wasm', '.wasm')

# Configure UTF-8 encoding safely on Windows consoles
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

from fastapi import FastAPI, UploadFile, File, Form, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
import re
import gui_server
from product import EDITION, INSTALLATION_ID
from credentials import get_gemini_key, set_gemini_key

from config import BASE_DIR, AUDIO_DIR, MODELS_DIR, VOICES_DIR, OLLAMA_MODEL, VOICE_PRESETS, RVC_SERVER_URL, OLLAMA_VISION_MODEL, canonical_voice_id, DEFAULT_VOICE_ID
from tts import speech_notice

# Directories
STATIC_DIR = BASE_DIR / "static"
SETTINGS_FILE = BASE_DIR / "settings.json"
if EDITION=='vtuber' or os.environ.get('SAKURA_VTUBER_INSTANCE')=='1':
    from vtuber_instances import instance_index
    if instance_index()>1:
        import tempfile
        instance_root=Path(os.environ.get('SAKURA_INSTANCE_PROFILE') or tempfile.mkdtemp(prefix='sakura-vtuber-settings-'))
        instance_settings=instance_root/'settings.json'
        instance_settings.parent.mkdir(parents=True,exist_ok=True)
        if not instance_settings.exists():instance_settings.write_text('{"selected_model":"","fresh_instance":true,"vtuber_tracking_only":true}',encoding='utf-8')
        SETTINGS_FILE=instance_settings

MODELS_DIR.mkdir(exist_ok=True)
VOICES_DIR.mkdir(exist_ok=True)

def scan_rvc_models():
    """Scan the voices/ directory for subfolders with .pth and optional .index files."""
    models = []
    if not VOICES_DIR.exists():
        return models
    for item in VOICES_DIR.iterdir():
        if item.is_dir():
            pths = list(item.glob("*.pth"))
            if pths:
                pth_file = pths[0]
                indexes = list(item.glob("*.index"))
                index_file = indexes[0] if indexes else None
                models.append({
                    "id": f"rvc_{item.name.lower()}",
                    "name": f"🎤 [RVC] {item.name.capitalize()}",
                    "character": item.name,
                    "pth": str(pth_file.relative_to(BASE_DIR)).replace("\\", "/"),
                    "index": str(index_file.relative_to(BASE_DIR)).replace("\\", "/") if index_file else None,
                    "has_index": index_file is not None,
                })
    return models

def get_settings():
    default = {
        "llm_provider": "ollama",
        "ollama_model": OLLAMA_MODEL,
        "game_ollama_model": "", "game_cloud_auto_enabled": True, "game_play_mode": "singleplayer", "game_vram_auto_close_enabled": True,
        "ollama_models_folder": "",
        "ollama_context": 4096,
        "gemini_fallback_enabled": False,
        "strata_connected": False,
        "local_timeout": 20,
        "gemini_model": "gemini-flash-latest",
        "cloud_model": "", "cloud_endpoint": "", "cloud_vision": False,
        "last_cloud_provider": "gemini",
        "assistant_name": "Sakura",
        "user_address": "sir",
        "conversation_mode": "friend",
        "avatar_emotion": "auto",
        "news_area": "",
        "evidence_confidence_threshold": 0.9,
        "response_restriction_level": "off",
        # Off by default: the app has always forgotten on purpose, and turning that into a saved
        # personal database is the user's choice to make, not a silent side effect of a new module.
        "long_term_memory": False,
        # On by default: it changes only pacing and familiarity wording, keeps three numbers and a
        # few counters in one local file, and stores no message text. Turn it off to make that state
        # silent; nothing about it is claimed as a feeling.
        "relationship_adaptation": True,
        "web_search_enabled": True,
        "phone_link_enabled":False,
        "phone_system_access_enabled":False,
        "phone_clipboard_enabled":False,
        "chat_retention_days": 30,  # Auto-delete chat history after N days (0=keep forever)
        "vtuber_name": "Sakura",
        "avatar_presentation": "auto",
        "user_title": "Master",
        "wake_word": "hey sakura",
        "wake_word_enabled": True,
        "computer_control_enabled": False,
        "computer_access_level": "restricted",
        "pc_action_review_required": False,
        "selected_voice": "kokoro_af_heart",
        "avatar_voice_mode": "automatic",
        "tts_pitch": "+0Hz",
        "tts_rate": "+0%",
        "selected_model": "pmx/evelyn/model.pmx",
        "rvc_model": "",
        "rvc_index": "",
        "rvc_pitch": 0,
        "rvc_index_rate": 0.75,
        "env_color": "#ff6ea7",
        "env_intensity": 1.0,
        "env_rgb_breathing": False,
        "ui_theme": None,
        "preserve_configuration_on_reinstall": True,
    }
    if SETTINGS_FILE.exists():
        try:
            import json
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            default.update(data)
        except Exception:
            pass
    # The unified app moved into Sakura/. Keep the existing bundled model
    # selection valid after that move without changing custom external stores.
    old_store = BASE_DIR.parent / 'llm-models'
    local_store = BASE_DIR / 'llm-models'
    if default.get('ollama_models_folder') and Path(default['ollama_models_folder']) == old_store and local_store.is_dir():
        default['ollama_models_folder'] = str(local_store)
    if EDITION == 'vtuber':default['vtuber_tracking_only']=True
    default['product_edition']=EDITION
    default['selected_voice']=canonical_voice_id(default.get('selected_voice',DEFAULT_VOICE_ID))
    if default['avatar_voice_mode'] not in ('automatic', 'preset'):
        default['avatar_voice_mode'] = 'automatic'
    # Do not rewrite old registrations or delete GGUFs. Only substitute a real
    # installed tag when a pre-consolidation setting points to a retired worker.
    if any(str(default.get(k, '')).startswith('sakura-native:') for k in ('ollama_model','game_ollama_model')):
        tags = _agent_local_model_names(default)
        if str(default['ollama_model']).startswith('sakura-native:'):
            default['ollama_model'] = OLLAMA_MODEL if OLLAMA_MODEL in tags or not tags else tags[0]
        if str(default.get('game_ollama_model')).startswith('sakura-native:'):
            default['game_ollama_model'] = ''
    return default

def save_settings(data: dict):
    import json
    cur = get_settings()
    data = {key: value for key, value in data.items() if key not in ("gemini_api_key", "gemini_key_set", "clear_gemini_key", "api_key", "cloud_api_key", "cloud_key_set", "clear_cloud_key")}
    for secret in ('gemini_api_key','api_key','cloud_api_key'):cur.pop(secret,None)
    if 'selected_voice' in data:
        data.setdefault('avatar_voice_mode', 'preset')
    cur.update(data)
    try:
        from cloud_api import PROVIDERS
        # Remember the model each cloud provider was configured with, so a saved key for a
        # provider without a default model (OpenRouter, Groq, xAI) can still answer as a fallback.
        if cur.get('llm_provider') in PROVIDERS and cur.get('cloud_model'):
            cur.setdefault('cloud_models', {})[cur['llm_provider']] = cur['cloud_model']
    except Exception:
        pass
    if cur.get('llm_provider') not in ('ollama','auto'):cur['last_cloud_provider']=cur['llm_provider']
    cur['selected_voice']=canonical_voice_id(cur.get('selected_voice',DEFAULT_VOICE_ID))
    # Write beside the real file, then swap: a crash mid-write cannot leave a
    # truncated settings file that get_settings() silently falls back to defaults.
    handle = tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=str(SETTINGS_FILE.parent),
                                         prefix='.settings-', suffix='.tmp', delete=False)
    try:
        with handle:
            json.dump(cur, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, SETTINGS_FILE)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise
    return cur

def public_settings(settings):
    result = {key: value for key, value in settings.items() if key not in ('gemini_api_key','api_key','cloud_api_key')}
    result["chat_retention_days"] = settings.get("chat_retention_days", 30)
    try:
        result["gemini_key_set"] = bool(get_gemini_key())
    except OSError:
        result["gemini_key_set"] = False
    from credentials import get_cloud_key
    try:result['cloud_key_set']=bool(get_cloud_key(settings.get('llm_provider',''),settings.get('cloud_endpoint','')))
    except (OSError,ValueError):result['cloud_key_set']=False
    try:result['brave_key_set']=bool(get_cloud_key('brave'))
    except (OSError,ValueError):result['brave_key_set']=False
    try:
        import strata_bridge
        result['strata_connected']=bool(strata_bridge.connected())
    except Exception:
        result['strata_connected']=False
    return result


def configure_saved_ai(model,settings):
    provider=settings.get('llm_provider','ollama')
    model.web_search_enabled=bool(settings.get('web_search_enabled',True))
    if provider in ('ollama','gemini'):
        model.configure_provider(provider,settings.get('gemini_model','gemini-flash-latest'),get_gemini_key())
    else:
        from credentials import get_cloud_key
        model.configure_cloud(provider,settings.get('cloud_model',''),get_cloud_key(provider,settings.get('cloud_endpoint','')),settings.get('cloud_endpoint',''),settings.get('cloud_vision',False))


# ── globals ────────────────────────────────────────────────────
llm = None
tts = None
stt = None
stt_task = None
stt_loader = None


async def prepare_game_local(cfg,active=None):
    """Select a game model and check headroom before any local warmup/inference."""
    from game_startup import snapshot,decision
    if not llm or EDITION=='vtuber' or getattr(app.state,'tracking_only',False) or cfg.get('llm_provider')!='ollama':return {}
    if getattr(llm,'provider','ollama')=='strata':return {}  # Strata owns the GPU while connected
    gate=getattr(app.state,'game_ai_lock',None)
    if gate is None:gate=app.state.game_ai_lock=asyncio.Lock()
    async with gate:
        game=await run_in_threadpool(snapshot)
        if active is not None:game={**game,'detected':active}
        plan=decision(cfg,game)
        app.state.startup_game={**game,'selection':plan}
        app.state.game_model_active=plan['active']
        # A pressure-triggered cloud session must not be overwritten by late
        # renderer readiness or the first frontend game-detection tick.
        if getattr(app.state,'game_cloud_fallback_active',False):return plan
        llm.game_resource_hold=plan['reason'] or 'Checking the local AI game profile. Please wait.'
        from llm import MissingLocalModel
        async def configure():
            await run_in_threadpool(llm.configure_local,plan['model'],cfg.get('ollama_models_folder',''),
                cfg.get('gemini_fallback_enabled',False),cfg.get('ollama_context',4096),cfg.get('local_timeout',20),validate=plan['active'])
        try:
            try:
                await configure()
            except MissingLocalModel:
                # Never override an explicit game profile or load a larger model
                # without recalculating headroom for that model.
                primary = cfg.get('ollama_model', '')
                if (not plan['active'] or cfg.get('game_ollama_model') or plan['blocked']
                        or primary == plan['model'] or not primary.lower().startswith('qwen3-vl:')):
                    raise
                alternate = decision({**cfg, 'game_ollama_model':primary}, game)
                if alternate['blocked']:
                    raise
                plan = alternate
                app.state.startup_game['selection'] = plan
                await configure()
            if plan['active'] and not plan['model'].lower().startswith('qwen3-vl:'):
                from local_model_manager import model_details
                info=await run_in_threadpool(model_details,plan['model'],cfg.get('ollama_models_folder',''))
                if not info.get('vision'):raise ValueError('Select an installed vision-capable game model in AI settings.')
                llm.vision_model=plan['model']
        except (ValueError,OSError,RuntimeError) as error:
            llm.game_resource_hold='Local AI has not loaded: '+str(error)[:350]
            plan={**plan,'blocked':True,'reason':llm.game_resource_hold}
        if plan['blocked']:
            llm.game_resource_hold=plan['reason']
            # Missing models and failed game detection aren't GPU pressure.
            if not plan['active'] or not plan.get('vram_pressure'):
                app.state.startup_game['selection']=plan
                return plan
            try:
                fallback=await game_mode_cloud_fallback({'active':True})
                if isinstance(fallback,dict) and fallback.get('active'):
                    llm.game_resource_hold=''
                    plan={**plan,'cloud':fallback.get('provider')}
                elif isinstance(fallback,dict):plan['reason']+=' '+str(fallback.get('reason',''))
            except Exception:plan['reason']+=' Cloud fallback is unavailable.'
            if not plan.get('cloud'):llm.game_resource_hold=plan['reason']
        else:llm.game_resource_hold=''
        app.state.startup_game['selection']=plan
        return plan


async def try_parallel_warmup(setup):
    """Reserve at least 8 GiB for a small Qwen runner plus avatar uploads.
    Unknown headroom, games and larger models retain the renderer-ready path.
    """
    state = app.state
    if state.llm_warmup is not None or state.game_model_active or not llm or getattr(llm,'game_resource_hold',''):
        return
    try:
        from hardware_metrics import sample_windows
        rows = (await asyncio.to_thread(sample_windows, .05))['gpus']
        dedicated = [row for row in rows if row['vram_total_bytes'] >= 4 * 1024**3]
        if len(dedicated) != 1:
            return
        gpu = dedicated[0]
        if not 0 <= gpu['vram_used_bytes'] <= gpu['vram_total_bytes'] - 8 * 1024**3:
            return
    except (ImportError, OSError, RuntimeError, KeyError, TypeError, ValueError):
        return
    # Probe headroom alongside game detection, but never start inference
    # before local model selection and the game safety checks complete.
    await asyncio.shield(setup)
    # Renderer readiness or a mode change can win while counters are sampled.
    if (state.local_setup is setup and state.llm_warmup is None and not state.tracking_only
            and not state.game_model_active and not state.ai_unloaded and llm and llm.provider == 'ollama'
            and llm.model in ('qwen3-vl:4b-instruct','qwen3-vl:2b-instruct') and llm.context_length <= 4096):
        state.llm_warmup = asyncio.create_task(warmup_game_local(reuse_startup_setup=True))


async def warmup_game_local(*, reuse_startup_setup=False):
    setup=getattr(app.state,'local_setup',None)
    if setup is not None:await asyncio.shield(setup)
    if not llm or getattr(app.state,'tracking_only',False) or llm.provider!='ollama':return
    if setup is None or not reuse_startup_setup:
        await prepare_game_local(get_settings())
    if llm.provider=='ollama' and not getattr(llm,'game_resource_hold',''):
        await asyncio.to_thread(llm.warmup)


async def sync_selected_rvc_service():
    from rvc_manager import ensure_rvc_service, stop_rvc_service
    if tts and tts.rvc_model and not getattr(app.state, 'tracking_only', False):
        await run_in_threadpool(ensure_rvc_service)
    else:
        await run_in_threadpool(stop_rvc_service)


def switch_voice(preset_id):
    """Apply a voice named in chat or speech. The Settings page stays the way to reach an imported RVC model."""
    from config import VOICE_PRESETS, canonical_voice_id, voice_language
    selected = canonical_voice_id(preset_id)
    if selected.startswith('rvc_'):
        raise ValueError('The imported RVC voice needs its model files chosen from Settings, so pick it there.')
    catalog = list(VOICE_PRESETS)
    if selected.startswith('system_'):
        from system_speech import system_voice_presets
        catalog = system_voice_presets()
        if not any(p['id'] == selected for p in catalog):
            raise ValueError('That Offline voice is no longer installed. Choose another Windows voice.')
    name = next((p['name'] for p in catalog if p['id'] == selected), selected)
    updated = save_settings({'selected_voice': selected})
    language = voice_language(selected)
    if llm:
        llm.reply_language = language
    if tts:
        tts.set_voice_preset(selected, updated.get('tts_pitch'), updated.get('tts_rate'))
        tts.avatar_voice_mode = updated.get('avatar_voice_mode', 'preset')
        # A Kokoro or Windows voice needs no RVC worker; leaving it running would hold the GPU.
        from rvc_manager import stop_rvc_service
        stop_rvc_service()
    return {'ok': True,
            'reply': f"Okay, I'll use {name}." + (f' I will answer in {language} now.' if language != 'English' else ''),
            'data': {'preset': selected, 'language': language}}


def selectable_models(settings=None):
    """Return installed Ollama tags from the selected model folder."""
    from model_selection import label_of
    cfg = settings or get_settings()
    models = [{'name': name, 'label': label_of(name), 'engine': 'ollama'}
              for name in _agent_local_model_names(cfg)]
    return models


def switch_model(label=''):
    """Point the next replies at another installed model, naming it before that model loads."""
    from model_selection import resolve
    if not llm:
        return {'ok': False, 'reply': 'My AI is still starting up. Try that again in a moment.', 'data': {}}
    cfg = get_settings()
    choice = resolve(label, selectable_models(cfg))
    if 'model' not in choice:
        named = ' or '.join(str(model['label']) for model in choice['options'][:4])
        lead = 'None of my installed models is the one I use by default.' if choice.get('default') \
            else 'More than one installed model sounds like that.' if 'ambiguous' in choice \
            else 'No installed AI model matches that name.'
        return {'ok': False, 'reply': lead + (' I have ' + named + '.' if named else ' None is installed yet.'),
                'data': {}}
    model = choice['model']
    if cfg.get('llm_provider') == 'ollama' and cfg.get('ollama_model') == model['name']:
        return {'ok': True, 'reply': f'I am already answering with {model["label"]}.', 'data': {'model': model['name']}}
    # Saying it before configuring is what matters here: the load itself waits for the next reply,
    # and a cold Colibri file can take minutes that the sentence must not be spoken into.
    llm.announce_switch(f'Switching to {model["label"]}.')
    try:
        llm.configure_local(model['name'], cfg.get('ollama_models_folder', ''),
                            cfg.get('gemini_fallback_enabled', False), cfg.get('ollama_context', 4096),
                            cfg.get('local_timeout', 20), validate=True)
    except (ValueError, OSError) as error:
        llm.announce_switch('')
        return {'ok': False, 'reply': f'I could not switch to {model["label"]}. {error}', 'data': {}}
    save_settings({'llm_provider': 'ollama', 'ollama_model': model['name']})
    return {'ok': True, 'reply': f'Okay, switching to {model["label"]}.', 'data': {'model': model['name']}}


def forget_about(topic):
    """Forget one named topic from saved memory. A full reset still belongs to the Settings page."""
    whole = re.sub(r'[^a-z]+', '', str(topic or '').casefold())
    if whole in {'everything', 'all', 'allofit', 'everymemory', 'mymemory', 'yourmemory', 'memories', 'allmemories',
                 'allofmymemory', 'allyouremember'}:
        return {'ok': True, 'data': {},
                'reply': 'Use Clear memory in Settings to forget everything. Here I only forget a topic you name.'}
    if llm is None:
        raise RuntimeError('My memory is still starting up. Try that again in a moment.')
    reply = llm.forget_about(topic)
    if desktop_transcript is not None:
        desktop_transcript.forget(topic, llm._topic_words)
    return {'ok': True, 'reply': reply, 'data': {}}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global llm, tts, stt, stt_task, stt_loader
    print("\n⏳ Loading components…")

    from tts import TextToSpeech
    if EDITION=='vtuber':
        llm=None
    else:
        from llm import LLM
        llm=LLM(persist_memory=False)
    cfg = get_settings()
    startup_mode = os.environ.pop('SAKURA_START_MODE', '')
    if EDITION=='vtuber':startup_mode='vtuber'
    startup_key = os.environ.pop('SAKURA_START_GEMINI_KEY', '')
    if startup_mode in ('local', 'gemini', 'vtuber'):
        changes = {'vtuber_tracking_only': startup_mode == 'vtuber'}
        if startup_mode != 'vtuber':
            changes['llm_provider'] = (cfg.get('llm_provider','gemini') if cfg.get('llm_provider')!='ollama' else cfg.get('last_cloud_provider','gemini')) if startup_mode=='gemini' else 'ollama'
        if startup_mode == 'local':
            # Choosing Local is an explicit local-only session, even if an
            # earlier session enabled the optional cloud fallback.
            changes['gemini_fallback_enabled'] = False
        if startup_mode == 'gemini' and startup_key:
            from cloud_api import detect_provider, PROVIDERS
            from credentials import set_cloud_key
            chosen=os.environ.pop('SAKURA_START_API_PROVIDER','auto')
            provider=detect_provider(startup_key) if chosen=='auto' else chosen
            changes['llm_provider']=provider
            startup_model=os.environ.pop('SAKURA_START_CLOUD_MODEL','').strip()
            if provider=='gemini':
                if startup_model and re.fullmatch(r'[A-Za-z0-9._-]{1,100}',startup_model):changes['gemini_model']=startup_model
                set_gemini_key(startup_key)
            else:
                changes.update(cloud_model=startup_model or (cfg.get('cloud_model','') if cfg.get('llm_provider')==provider else PROVIDERS[provider][1]),cloud_endpoint=PROVIDERS[provider][0],cloud_vision=PROVIDERS[provider][2])
                set_cloud_key(provider,startup_key)
        cfg = save_settings(changes)
    _app.state.startup_mode = startup_mode
    if llm:configure_saved_ai(llm,cfg)
    _app.state.tracking_only = False if startup_mode == 'agent' else bool(cfg.get('vtuber_tracking_only', False))
    _app.state.ai_unloaded = _app.state.tracking_only
    if llm and cfg.get('strata_connected') and not _app.state.tracking_only and EDITION != 'vtuber' \
            and startup_mode in ('', 'agent'):
        # The last session left chat on Strata. Reconnect only when Strata is actually running;
        # otherwise the configured provider (and local models) stay in charge.
        import strata_bridge
        try:
            if await run_in_threadpool(strata_bridge.running_processes):
                await run_in_threadpool(strata_bridge.connect)
        except Exception:
            pass
    if os.getenv('SAKURA_DESKTOP') == '1' and EDITION != 'vtuber' and not _app.state.tracking_only:
        from voice_catalog import uses_kokoro
        if uses_kokoro(cfg.get("selected_voice", "kokoro_af_heart")):
            from kokoro_speech import prepare_cached
            _app.state.voice_prewarm = asyncio.create_task(asyncio.to_thread(prepare_cached))
    _app.state.local_setup = None
    _app.state.renderer_ready = False
    _app.state.llm_warmup = None
    _app.state.game_ai_lock=asyncio.Lock()
    _app.state.game_model_active=False
    _app.state.game_cloud_fallback_active=False
    _app.state.startup_game={}
    async def configure_startup_local():
        # Start only the server in parallel. Weights wait for GPU and game checks.
        folder = cfg.get('ollama_models_folder')
        if folder and os.environ.get('SAKURA_DESKTOP') == '1':
            from ollama_runtime import server_for_folder
            async def start_private():
                try:
                    await asyncio.to_thread(server_for_folder, folder)
                except (OSError, RuntimeError, ValueError):
                    pass  # configure_local owns retries and the user-facing error.
            await asyncio.gather(start_private(), prepare_game_local(cfg))
        elif (not folder and os.name == 'nt' and os.environ.get('SAKURA_DESKTOP') == '1'
              and cfg.get('ollama_model','').startswith('qwen3-vl:')):
            from ollama_runtime import ensure_default_server
            await asyncio.gather(asyncio.to_thread(ensure_default_server), prepare_game_local(cfg))
        else:
            await prepare_game_local(cfg)
    if not _app.state.tracking_only and cfg['llm_provider'] == 'ollama':
        if os.environ.get('SAKURA_DESKTOP') == '1':
            _app.state.local_setup = asyncio.create_task(configure_startup_local())
            if (os.name == 'nt' and cfg.get('ollama_model') in ('qwen3-vl:4b-instruct','qwen3-vl:2b-instruct')
                    and int(cfg.get('ollama_context',4096)) <= 4096):
                _app.state.early_warmup = asyncio.create_task(try_parallel_warmup(_app.state.local_setup))
        else:
            await configure_startup_local()
            _app.state.llm_warmup = asyncio.create_task(warmup_game_local())
    if llm:
        llm.tracking_only = _app.state.tracking_only
        llm.set_assistant_name(cfg.get("assistant_name", "Sakura"))
        llm.set_vtuber_name(cfg.get('vtuber_name','Sakura'))
        llm.avatar_presentation=cfg.get('avatar_presentation','auto')
        llm.user_address=cfg.get('user_address','sir')
        llm.conversation_mode=cfg.get('conversation_mode','friend')
        if cfg.get('long_term_memory'):
            await run_in_threadpool(llm.configure_long_term_memory, True)
        # Always applied, on or off: the switch decides whether the state reaches the prompt, and the
        # settings screen reads the same object either way.
        await run_in_threadpool(llm.configure_relationship, bool(cfg.get('relationship_adaptation', True)))
        # Opening the card store writes nothing: the file appears with the first import or switch.
        await run_in_threadpool(llm.configure_personas)
        # Same for the task archive: reading it is harmless, and it is created by Agent mode, not here.
        await run_in_threadpool(llm.configure_task_history)
    if os.environ.get('SAKURA_DESKTOP') == '1' and not _app.state.tracking_only and llm and llm.provider == 'ollama':
        # Load ordinary chat parsers while the local model starts. No commands,
        # API calls or chat turns are executed by the warmup.
        def prepare_chat_parsers():
            import importlib
            for name in ('native_chat_prompt', 'response_evidence', 'avatar_selection',
                         'dance_commands', 'assistant_commands', 'current_information',
                         'factual_grounding', 'learned_answers', 'search_confirmation',
                         'companion_dialogue', 'companion_emotions', 'spoken_text',
                         'conversation_modes', 'api_key_chat', 'avatar_room', 'avatar_gestures',
                         'teacher_agent_chat', 'hardware_details', 'command_approval',
                         'chat_attachments', 'agent_handoff', 'token_budget_check',
                         'persona_grounding', 'local_clock', 'user_address', 'model_identity',
                         'model_selection', 'avatar_expression_command', 'desktop_control',
                         'spoken_voice', 'steam_commands', 'drive_chat', 'assistant_reminders',
                         'calendar_chat', 'broadcast_effects', 'assistant_tools', 'singing',
                         'comfy_tools', 'speaker_profiles', 'booking_workflow', 'memory_archaeology'):
                try:
                    importlib.import_module(name)
                except ImportError:
                    continue
            # Compile the speech classifier's regexes without executing a command,
            # storing a conversation turn or creating an approval.
            try:
                from command_approval import _needs_review
                _needs_review('Hello')
            except (ImportError, ValueError):
                pass
        _app.state.chat_parsers = asyncio.create_task(asyncio.to_thread(prepare_chat_parsers))
    tts = TextToSpeech()
    def companion_voice_allowed():
        from personal_features import features
        return EDITION != 'vtuber' and not getattr(app.state, 'tracking_only', False) and not features().guest()
    tts.companion_studio_allowed = companion_voice_allowed

    # Apply saved voice settings
    v_id = cfg.get("selected_voice", "kokoro_af_heart")
    from config import voice_language
    if llm:llm.reply_language = voice_language(v_id)
    tts.set_voice_preset(v_id, cfg.get("tts_pitch"), cfg.get("tts_rate"))
    tts.avatar_voice_mode = cfg["avatar_voice_mode"]
    if v_id.startswith("rvc_") and cfg.get("rvc_model"):
        pth_path = str(BASE_DIR / cfg["rvc_model"])
        idx_path = str(BASE_DIR / cfg["rvc_index"]) if cfg.get("rvc_index") else None
        if Path(pth_path).is_file():
            tts.set_rvc_model(
                pth_path,
                idx_path if not idx_path or Path(idx_path).is_file() else None,
                pitch=cfg.get("rvc_pitch", 0),
                index_rate=cfg.get("rvc_index_rate", 0.75),
            )
        else:
            print(f"  ⚠️ Saved voice model is missing: {pth_path}. Falling back to Sakura voice.")
            tts.set_voice_preset("kokoro_af_heart", cfg.get("tts_pitch"), cfg.get("tts_rate"))

    _app.state.rvc_startup = None
    if os.environ.get('SAKURA_DESKTOP') == '1' and tts.rvc_model and not _app.state.tracking_only:
        _app.state.rvc_startup_pending = True
    else:
        _app.state.rvc_startup_pending = False
        try:
            await sync_selected_rvc_service()
        except RuntimeError as exc:
            print(f'  RVC startup: {exc}', flush=True)

    # STT is optional for GUI (browser can record → send audio)
    def load_stt(cached_only=False):
        global stt
        try:
            from stt import SpeechToText
            stt = SpeechToText(cached_only=cached_only, accelerate=cached_only)
        except Exception as exc:
            print(f"  ⚠️  STT unavailable (voice input disabled): {exc}")
            stt = None
    stt_loader = load_stt
    # Avoid initializing native Whisper libraries during Qt window startup.
    # The SSD profile can prepare cached speech after renderer readiness.
    stt_task = None if os.environ.get('SAKURA_DESKTOP') == '1' or _app.state.tracking_only else asyncio.create_task(asyncio.to_thread(load_stt))

    async def resume_interrupted_agent_tasks():
        setup=getattr(_app.state,'local_setup',None)
        if setup is not None and not setup.done():await asyncio.shield(setup)
        from agent_runtime import runtime as agent_runtime
        try:await asyncio.to_thread(agent_runtime.resume_after_restart,_agent_model_for)
        except Exception as error:print(f'  Agent auto-resume: {error}',flush=True)
    _app.state.agent_auto_resume = (None if _app.state.tracking_only else
                                    asyncio.create_task(resume_interrupted_agent_tasks()))
    # Google revokes an unused refresh token after six months, so keep the saved grants warm.
    from oauth_keepalive import start as start_oauth_keepalive
    start_oauth_keepalive()

    print("\n✅ All systems go!")
    if cfg.get('phone_link_enabled'):
        from mobile_link import link as phone_link
        phone_link.start(gui_server.port)
    print(f"🌐 Open  {gui_server.url()}  in your browser\n")

    # Auto-open browser
    if EDITION != 'vtuber' and not _app.state.tracking_only:
        from companion_iot import home
        await run_in_threadpool(home().start)
    if os.environ.get('SAKURA_DESKTOP') != '1':
        webbrowser.open(gui_server.url())

    try:
        yield
    finally:
        if desktop_transcript is not None:
            await asyncio.to_thread(desktop_transcript.close)
        from oauth_keepalive import stop as stop_oauth_keepalive
        stop_oauth_keepalive()
        if EDITION != 'vtuber':
            from companion_iot import home
            await run_in_threadpool(home().stop)
        setup=getattr(_app.state,'local_setup',None)
        if setup is not None and not setup.done():await asyncio.shield(setup)
        agent_resume=getattr(_app.state,'agent_auto_resume',None)
        if agent_resume is not None and not agent_resume.done():await asyncio.shield(agent_resume)
        rvc_startup=getattr(_app.state,'rvc_startup',None)
        if rvc_startup is not None and not rvc_startup.done():await asyncio.shield(rvc_startup)
        if llm and not getattr(llm,'persist_memory',False):
            await run_in_threadpool(llm.clear_history)
        from screen_audio import listener as audio_listener
        await run_in_threadpool(audio_listener.stop)
        from mobile_link import link as phone_link
        phone_link.stop()
        from spout_output import output as spout_sender
        await run_in_threadpool(spout_sender.stop)
        from ndi_output import output as ndi_sender
        await run_in_threadpool(ndi_sender.stop)
        from cubism_editor import cubism_editor
        await run_in_threadpool(cubism_editor.disconnect)
        from vmc_sender import sender as vmc_sender
        await run_in_threadpool(vmc_sender.stop)
        from virtual_camera import output as virtual_camera_sender
        await run_in_threadpool(virtual_camera_sender.stop)
        from rvc_manager import stop_rvc_service
        await run_in_threadpool(stop_rvc_service)
        from live_chat import chat as youtube_inbox
        await run_in_threadpool(youtube_inbox.stop)
        from nvidia_ar_tracker import tracker as nvidia_face_tracker
        await run_in_threadpool(nvidia_face_tracker.stop)
        from nvidia_expressionapp_tracker import tracker as nvidia_dlc_tracker
        await run_in_threadpool(nvidia_dlc_tracker.stop)
        from ollama_runtime import stop
        await run_in_threadpool(stop)


app = FastAPI(title="Sakura", lifespan=lifespan)

@app.middleware('http')
async def revalidate_app_code(request, call_next):
    response=await call_next(request)
    path=request.url.path
    if path=='/' or (path.startswith('/static/') and path.endswith(('.js','.mjs','.css','.html'))):
        # Keep cached code, but check its ETag/mtime on each load. Models and
        # large textures retain their normal cache behavior.
        response.headers['Cache-Control']='no-cache'
    return response

@app.get('/api/reminders')
async def list_reminders():
    if EDITION=='vtuber' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Timers and alarms are available in Companion mode.'},409)
    from assistant_reminders import reminders
    from assistant_reminders import archaeology_nudge
    return {'items':await run_in_threadpool(reminders.list),'archaeology_nudge':await run_in_threadpool(archaeology_nudge)}

@app.post('/api/reminders/dismiss')
async def dismiss_reminder(payload:dict):
    if EDITION=='vtuber' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Timers and alarms are available in Companion mode.'},409)
    from assistant_reminders import reminders
    return {'ok':await run_in_threadpool(reminders.dismiss,str(payload.get('id','')),payload.get('snooze') is True)}

@app.get('/api/companion/status')
async def companion_status():
    if EDITION=='vtuber' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Companion status is available in Companion mode.'},409)
    def read():
        from pathlib import Path
        from token_budget_check import status as budget_status
        from agent_learning import AgentLearning
        from conversation_modes import persona_active, PROFILE_DIR
        base=Path(__file__).resolve().parent/'desktop-profile'
        budget=budget_status()
        procedures=len(AgentLearning(base/'agent-learning.json').status()['procedures'])
        profile_files=[name for name in ('soul.md','persona.md','taste.md') if (PROFILE_DIR/name).is_file()]
        return {'budget':budget,'procedures':procedures,
                'persona':{'active':persona_active(),'files':profile_files,
                            'label':'custom profile' if profile_files else 'default'},
                'skills_export_dir':str(base/'agent-skills-export')}
    return await run_in_threadpool(read)

@app.post('/api/companion/budget')
async def companion_budget(payload:dict):
    if EDITION=='vtuber' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Token budgets are available in Companion mode.'},409)
    if set(payload)-{'daily_limit','reset'}:
        return JSONResponse({'error':'Invalid token budget request.'},400)
    def update():
        from token_budget_check import reset_budget, set_limit, status as budget_status
        if 'daily_limit' in payload:
            set_limit(payload.get('daily_limit'))
        if payload.get('reset') is True:
            reset_budget()
        return {'budget':budget_status()}
    try:
        return await run_in_threadpool(update)
    except ValueError as error:
        return JSONResponse({'error':str(error)},400)

@app.get('/api/companion/booking-workflow')
async def companion_booking_status(channel:str='desktop'):
    if EDITION=='vtuber' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Travel and shopping handoffs are available in Companion mode.'},409)
    from booking_workflow import status as booking_status
    return await run_in_threadpool(booking_status,channel[:40])

@app.post('/api/companion/booking-workflow')
async def companion_booking_action(payload:dict):
    if EDITION=='vtuber' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Travel and shopping handoffs are available in Companion mode.'},409)
    if set(payload)-{'action','channel','text'}:
        return JSONResponse({'error':'Invalid travel/shopping request.'},400)
    action=str(payload.get('action') or '').strip().lower()
    channel=str(payload.get('channel') or 'desktop')[:40]
    if action not in ('start','cancel'):
        return JSONResponse({'error':'Choose start or cancel.'},400)
    from booking_workflow import handle as booking_handle, cancel as booking_cancel
    if action=='cancel':
        return await run_in_threadpool(booking_cancel,channel)
    if get_settings().get('conversation_mode')!='teacher':
        return JSONResponse({'error':'Switch to Teacher mode before starting a travel or shopping request.'},409)
    text=payload.get('text')
    if not isinstance(text,str) or not 3<=len(text.strip())<=1000:
        return JSONResponse({'error':'Describe what you want to book or buy in one line.'},400)
    result=await run_in_threadpool(booking_handle,text,channel,allow_new=True)
    if not result:
        return JSONResponse({'error':'That did not look like a travel or shopping request. Say, for example, "book a train from Mumbai to Delhi tomorrow" or "order milk from Zepto".'},400)
    if result.get('needs_teacher'):
        return JSONResponse({'error':'Switch to Teacher mode before starting a travel or shopping request.'},409)
    return result

@app.middleware('http')
async def tracking_only_guard(request, call_next):
    # Only the exact signed webhook may enter through a public reverse proxy.
    if request.url.path == '/api/messaging/whatsapp/webhook' and request.method in ('GET', 'POST'):
        if EDITION == 'vtuber' or getattr(app.state, 'tracking_only', False):
            return JSONResponse({'error': 'Messaging webhook unavailable.'}, 403)
        return await call_next(request)
    if not _served_locally(request):
        return JSONResponse({'error': 'Only this computer can use Sakura.'}, 403)
    # These emailed GET links validate a single-use token in their own handler.
    email_link = request.method == 'GET' and request.url.path in (
        '/api/model-library/confirm', '/api/model-library/reset')
    from local_api_security import desktop_access_allowed
    sdk_request = request.method == 'POST' and request.url.path == '/api/sdk/chat'
    reset_form = request.method == 'POST' and request.url.path == '/api/model-library/reset'
    if not email_link and not sdk_request and not reset_form and not desktop_access_allowed(request):
        return JSONResponse({'error': 'Open Sakura from the desktop app. Browser access is disabled.'}, 403,
                            headers={'Cache-Control': 'no-store'})
    if (request.url.path.startswith('/api/') and not email_link
            and request.headers.get('sec-fetch-site', '').lower() == 'cross-site'):
        return JSONResponse({'error': 'Cross-site API requests are blocked.'}, 403)
    if request.url.path.startswith('/api/') and request.method not in ('GET','HEAD','OPTIONS') and not _started_locally(request):
        return JSONResponse({'error': 'Only this computer can use this feature.'}, 403)
    if request.url.path.startswith('/api/') and (not _served_locally(request) or (request.headers.get('origin') and not _started_locally(request))):
        return JSONResponse({'error':'Only this computer can use the Sakura API.'},403)
    from personal_features import features
    if features().guest() and request.url.path.startswith('/api/') and request.url.path not in ('/api/chat','/api/stt','/api/tts/speak','/api/features/status','/api/features/guest'):
        return JSONResponse({'error':'Owner services are paused during guest chat.'},409)
    # Loading the local speech engine is shared by Chat Reader and voice
    # changer; it does not enable AI replies in the tracking-only product.
    if request.url.path in ('/api/tts/kokoro','/api/tts/test'):return await call_next(request)
    if (EDITION=='vtuber' or getattr(app.state,'tracking_only',False)) and request.url.path.startswith(('/api/agent','/api/companion/agent-tasks')):
        return JSONResponse({'error':'Agent features are available in Companion mode only.'},409)
    if EDITION=='vtuber' and (request.url.path in ('/api/chat','/api/clear','/api/refresh-memory','/api/vtuber/connect','/api/vtuber/reply','/api/relationship') or request.url.path.startswith(('/api/ollama','/api/vision','/api/tts/','/api/long-term-memory','/api/personas')) or (request.url.path.startswith('/api/local') and not request.url.path.startswith('/api/local-model-library/'))):
        return JSONResponse({'error':'This feature is not available in Sakura VTuber.'},409)
    if (EDITION=='vtuber' or getattr(app.state,'tracking_only',False)) and (request.url.path in ('/api/clear','/api/refresh-memory','/api/llm/test') or request.url.path.startswith(('/api/long-term-memory','/api/memory-archaeology','/api/personas','/api/relationship','/api/assistant-tools'))):
        return JSONResponse({'error':'Assistant tools and memory are unavailable in VTuber mode. Switch to Companion mode.'},409)
    if request.url.path.startswith('/api/screen-audio') and (EDITION=='vtuber' or getattr(app.state, 'tracking_only', False)):
        return JSONResponse({'error': 'Screen audio is only available in AI modes.'}, 409)
    blocked = ('/api/tts/', '/api/vision', '/api/chat/attachments')
    if EDITION=='vtuber' and request.url.path.startswith('/api/chat/attachments'):
        return JSONResponse({'error':'Chat attachments are available in Sakura Companion AI modes.'},409)
    ai_request = request.url.path in ('/api/chat', '/api/stt', '/api/vtuber/connect', '/api/vtuber/reply') or request.url.path.startswith(blocked)
    if getattr(app.state, 'tracking_only', False) and ai_request:
        return JSONResponse({'error': 'AI and speech are paused in VTuber mode. Stop tracking to use AI VTuber.'}, 409)
    return await call_next(request)

from local_api_security import security_response_headers
app.middleware('http')(security_response_headers)

@app.get('/api/screen-audio/sources')
async def screen_audio_sources():
    from screen_audio import sources
    try:
        return {'sources': await run_in_threadpool(sources)}
    except Exception as error:
        return JSONResponse({'error': str(error)}, 503)


@app.post('/api/screen-audio')
async def screen_audio_control(payload: dict):
    global stt_task
    from screen_audio import listener
    if type(payload.get('enabled')) is not bool or type(payload.get('paused', False)) is not bool:
        return JSONResponse({'error': 'enabled and paused must be true or false'}, 400)
    if not payload['enabled']:
        return await run_in_threadpool(lambda: listener.configure(False, [], False, None))
    if stt is None and stt_task is not None and stt_task.done():
        stt_task = None
    if stt is None and stt_task is None and stt_loader is not None:
        stt_task = asyncio.create_task(asyncio.to_thread(stt_loader))
    if stt is None and stt_task is not None and not stt_task.done():
        await asyncio.shield(stt_task)
    if stt is None:
        return JSONResponse({'error': 'Speech recognition is unavailable.'}, 503)
    try:
        selected = payload.get('sources', ['default-output'])
        if payload.get('computer_only') is True or getattr(app.state, 'ai_vtuber_audio', False):
            from screen_audio import sources
            outputs = {source['id'] for source in await run_in_threadpool(sources) if source.get('kind') == 'output'}
            if not isinstance(selected, list) or any(source not in outputs for source in selected):
                raise ValueError('AI VTuber accepts computer playback audio only, not microphones.')
        return await run_in_threadpool(listener.configure, True, selected,
                                       payload.get('paused', False), stt.transcribe)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, 400)
    except Exception as error:
        return JSONResponse({'error': str(error)}, 503)


@app.get('/api/spout/status')
async def spout_status():
    from spout_output import output
    return output.status()

@app.post('/api/virtual-camera/configure')
async def configure_virtual_camera(payload: dict):
    from virtual_camera import output
    if type(payload.get('enabled')) is not bool:
        return JSONResponse({'error':'enabled must be true or false'},400)
    try:
        return await run_in_threadpool(output.configure,payload['enabled'],'Sakura')
    except ValueError as error:
        return JSONResponse({'error':str(error)},400)

@app.post('/api/virtual-camera/frame')
async def virtual_camera_frame(request: Request, width: int, height: int):
    from virtual_camera import output
    if not 1 <= width <= 1280 or not 1 <= height <= 1280:
        return JSONResponse({'error':'Invalid frame dimensions'},400)
    expected=width*height*4
    pixels=bytearray()
    async for chunk in request.stream():
        if len(pixels)+len(chunk)>expected:
            return JSONResponse({'error':'Frame exceeds expected size'},400)
        pixels.extend(chunk)
    try:
        output.submit(request.headers.get('x-camera-session',''),bytes(pixels),width,height)
        return {'ok':True,'device':output.status()['device']}
    except ValueError:
        return JSONResponse({'error':output.error or 'Virtual camera session stopped. Enable it again.'},409)

@app.get('/api/tracking/nvidia-sdk')
async def nvidia_sdk_status():
    from nvidia_ar_setup import sdk_status
    return await run_in_threadpool(sdk_status,get_settings().get('nvidia_ar_sdk_folder',''))

@app.post('/api/tracking/nvidia-sdk/download')
async def download_nvidia_sdk():
    from nvidia_ar_setup import CORE_DOWNLOAD_URL
    if sys.platform!='win32':
        return JSONResponse({'error':'This package is for Windows x64 RTX PCs.'},400)
    opened=await run_in_threadpool(webbrowser.open,CORE_DOWNLOAD_URL)
    return {'ok':bool(opened),'url':CORE_DOWNLOAD_URL,'message':'Download opened in your browser. Sign in to your own NVIDIA account if requested. After it finishes, choose Import downloaded SDK ZIP. Download progress is shown in your browser.'}

@app.post('/api/tracking/nvidia-sdk/import')
async def import_nvidia_sdk(request: Request, file: UploadFile = File(...)):
    from nvidia_ar_setup import import_sdk_archive
    if not _started_locally(request):
        return JSONResponse({'error':'The NVIDIA SDK package can only be imported from this computer.'},403)
    try:
        result=await run_in_threadpool(import_sdk_archive,file.file,BASE_DIR/'optional'/'nvidia-ar')
        save_settings({'nvidia_ar_sdk_folder':result['folder']})
        return result
    except Exception as error:
        return JSONResponse({'error':str(error)},400)
    finally:
        await file.close()

LOOPBACK_HOSTS = ('localhost', '127.0.0.1', '::1', '::ffff:127.0.0.1')

@app.get('/api/version')
def application_version():
    from product import VERSION, DISPLAY_NAME
    return {'version':VERSION,'product':DISPLAY_NAME}


def _served_locally(request: Request):
    """The GUI server listens on loopback only, so Host must name this machine.

    A page reached through DNS rebinding keeps its own domain in Host even after the
    name starts resolving to 127.0.0.1, and browsers omit Origin on same-origin GETs.
    """
    from urllib.parse import urlsplit
    try:
        parsed = urlsplit('//' + str(request.headers.get('host') or ''))
        host = (parsed.hostname or '').strip('[]')
        if (parsed.port or 80) != gui_server.port:return False
    except ValueError:
        return False
    return host in LOOPBACK_HOSTS


def _started_locally(request: Request):
    """Allow same-origin and native-webview calls; refuse POSTs driven by another website.

    A cross-origin page cannot read these responses, but a multipart or JSON POST still
    executes, so the endpoints that launch installers have to check who is asking.
    """
    from urllib.parse import urlsplit
    from local_api_security import is_internal
    if not _served_locally(request):return False
    try:
        host=urlsplit('//' + request.headers.get('host',''))
        bound_port=gui_server.port
        if (host.port or 80)!=bound_port:return False
    except ValueError:return False
    if is_internal(request):return True
    origin=str(request.headers.get('origin') or '').strip()
    if origin:
        return origin == str(request.base_url).rstrip('/')
    return request.headers.get('sec-fetch-site','').lower() in ('same-origin','none')



@app.post('/api/tracking/nvidia-sdk/install-features')
async def install_nvidia_sdk_features(request: Request):
    from nvidia_ar_feature_installer import installer
    from nvidia_ar_setup import sdk_status
    if not _started_locally(request):
        return JSONResponse({'error':'NVIDIA feature installation can only be started from this computer.'},403)
    try:
        payload=await request.json()
        api_key=str(payload.get('api_key','')).strip()
        folder=str(payload.get('folder') or get_settings().get('nvidia_ar_sdk_folder','')).strip()
        detected=await run_in_threadpool(sdk_status,folder)
        if not detected.get('installed'):
            return JSONResponse({'error':'Install NVIDIA AR SDK Core first, then install the face-tracking features.'},409)
        save_settings({'nvidia_ar_sdk_folder':detected['folder']})
        result=await run_in_threadpool(installer.start,detected['folder'],api_key)
        # Never echo or persist the submitted NGC key.
        return result
    except (ValueError,FileNotFoundError,RuntimeError) as error:
        return JSONResponse({'error':str(error)},400)
    except Exception as error:
        return JSONResponse({'error':f'Could not start NVIDIA feature setup: {error}'},400)

@app.get('/api/tracking/nvidia-sdk/install-features')
async def nvidia_sdk_features_install_status():
    from nvidia_ar_feature_installer import installer
    return installer.status()

@app.get('/api/tracking/nvidia-ar')
async def nvidia_ar_tracking_status():
    from nvidia_ar_tracker import tracker
    return tracker.snapshot()

@app.post('/api/tracking/nvidia-ar/start')
async def start_nvidia_ar_tracking(request: Request):
    from nvidia_ar_setup import sdk_status
    from nvidia_ar_tracker import tracker
    if not _started_locally(request):
        return JSONResponse({'error':'NVIDIA AR tracking can only be started from this computer.'},403)
    detected=await run_in_threadpool(sdk_status,get_settings().get('nvidia_ar_sdk_folder',''))
    if not detected.get('tracking_ready'):
        return JSONResponse({'error':detected.get('message','NVIDIA AR SDK is not ready.'),'sdk':detected},409)
    try:
        return await run_in_threadpool(tracker.start,detected['folder'])
    except Exception as error:
        return JSONResponse({'error':str(error)},500)

@app.post('/api/tracking/nvidia-ar/frame')
async def submit_nvidia_ar_frame(request: Request, width: int, height: int):
    from nvidia_ar_tracker import tracker
    try:
        payload=await request.body()
        await run_in_threadpool(tracker.submit_frame,payload,width,height)
        return {'ok':True}
    except (ValueError,RuntimeError) as error:
        return JSONResponse({'error':str(error)},409)

@app.post('/api/tracking/nvidia-ar/stop')
async def stop_nvidia_ar_tracking():
    from nvidia_ar_tracker import tracker
    await run_in_threadpool(tracker.stop)
    return {'ok':True,'running':False}

@app.get('/api/tracking/nvidia-expressionapp')
async def nvidia_expressionapp_status():
    from nvidia_expressionapp_tracker import tracker, detect_installed_folder
    result=tracker.snapshot()
    result['folder']=get_settings().get('nvidia_expressionapp_folder') or detect_installed_folder()
    result['camera']=get_settings().get('nvidia_expressionapp_camera',0)
    return result

@app.post('/api/tracking/nvidia-expressionapp/install')
async def install_nvidia_expressionapp(request: Request):
    if not _started_locally(request):return JSONResponse({'error':'The Steam DLC installer can only be started from this computer.'},403)
    if sys.platform!='win32':return JSONResponse({'error':'The Steam NVIDIA Broadcast Tracker DLC runs on Windows only.'},400)
    from nvidia_expressionapp_tracker import detect_installed_folder
    detected=detect_installed_folder()
    if detected:
        save_settings({'nvidia_expressionapp_folder':detected})
        return {'ok':True,'installed':True,'folder':detected,'message':'NVIDIA tracker DLC is already installed and ready in Sakura.'}
    # Steam performs the authenticated download and keeps the DLC associated
    # with the user's VTube Studio base-app account; Sakura must not mirror it.
    uri='steam://install/2178540'
    opened=await run_in_threadpool(webbrowser.open,uri)
    if not opened:
        opened=await run_in_threadpool(webbrowser.open,'https://store.steampowered.com/app/2178540/VTube_Studio__NVIDIA_Broadcast_Tracker/')
    return {'ok':bool(opened),'installed':False,'message':'Steam was opened for the NVIDIA Broadcast Tracker DLC. Confirm Install in Steam; Sakura will detect it when the download finishes.' if opened else 'Could not open Steam. Start Steam and try again.'}

@app.post('/api/tracking/nvidia-expressionapp/settings')
async def save_nvidia_expressionapp_settings(request: Request):
    payload=await request.json()
    folder=str(payload.get('folder','')).strip()
    camera=max(0,min(5,int(payload.get('camera',0))))
    if folder:
        from nvidia_expressionapp_tracker import ExpressionAppTracker
        try:folder=str(ExpressionAppTracker.validate_folder(folder))
        except (ValueError,OSError) as error:return JSONResponse({'error':str(error)},400)
    save_settings({'nvidia_expressionapp_folder':folder,'nvidia_expressionapp_camera':camera})
    return {'ok':True,'folder':folder,'camera':camera}

@app.post('/api/tracking/nvidia-expressionapp/start')
async def start_nvidia_expressionapp_tracking():
    from nvidia_expressionapp_tracker import tracker, detect_installed_folder
    config=get_settings()
    folder=str(config.get('nvidia_expressionapp_folder','')).strip() or detect_installed_folder()
    if not folder:return JSONResponse({'error':'Choose the installed VTube Studio NVIDIA tracker folder first. This is the Steam DLC MXTracker/v2 folder.'},409)
    try:
        save_settings({'nvidia_expressionapp_folder':folder})
        return await run_in_threadpool(tracker.start,folder,config.get('nvidia_expressionapp_camera',0))
    except Exception as error:return JSONResponse({'error':str(error)},409)

@app.post('/api/tracking/nvidia-expressionapp/stop')
async def stop_nvidia_expressionapp_tracking():
    from nvidia_expressionapp_tracker import tracker
    await run_in_threadpool(tracker.stop)
    return {'ok':True,'running':False}

@app.get('/api/tracking/vbridger')
async def vbridger_tracking_status():
    """Receive VBridger VMC blendshape packets on localhost UDP."""
    from vbridger_receiver import receiver
    try:
        await run_in_threadpool(receiver.start)
    except OSError as error:
        return JSONResponse({'connected':False,'blendshapes':{},'error':f'Could not listen on 127.0.0.1:39539 ({error}). Close any other VMC receiver or change its port.'},409)
    return receiver.snapshot()

@app.get('/api/vmc/status')
async def vmc_status():
    from vmc_sender import sender
    return sender.status()


@app.post('/api/vmc/configure')
async def vmc_configure(payload: dict):
    from vmc_sender import sender
    if payload.get('enabled') is False:
        return await run_in_threadpool(sender.stop)
    return await run_in_threadpool(sender.configure, payload.get('host', '127.0.0.1'), payload.get('port', 39539), True)


@app.websocket('/ws/vmc')
async def vmc_socket(socket: WebSocket):
    """Receive tracking samples from the page and forward them as VMC OSC over UDP."""
    from urllib.parse import urlsplit
    from local_api_security import desktop_access_allowed
    origin = socket.headers.get('origin', '')
    try:
        parsed = urlsplit(origin)
        local = parsed.hostname in ('127.0.0.1', 'localhost', '::1')
        same = parsed.netloc.lower() == socket.headers.get('host', '').lower()
    except ValueError:
        local = same = False
    if not local or not same or parsed.scheme not in ('http', 'https') or not desktop_access_allowed(socket):
        await socket.close(code=1008)
        return
    await socket.accept()
    from vmc_sender import sender
    try:
        while True:
            sample = await socket.receive_json()
            if isinstance(sample, dict):
                sender.send(sample)
    except (WebSocketDisconnect, ValueError, OSError, RuntimeError):
        pass


@app.post('/api/spout/configure')
async def configure_spout(payload: dict):
    from spout_output import output
    if type(payload.get('enabled')) is not bool:
        return JSONResponse({'error':'enabled must be true or false'},400)
    try:
        return await run_in_threadpool(output.configure,payload['enabled'],payload.get('name','Sakura'))
    except ValueError as error:return JSONResponse({'error':str(error)},400)


@app.get('/api/ndi/status')
async def ndi_status():
    from ndi_output import output
    return output.status()


@app.post('/api/ndi/configure')
async def configure_ndi(payload: dict):
    from ndi_output import output
    if type(payload.get('enabled')) is not bool:
        return JSONResponse({'error': 'enabled must be true or false'}, 400)
    try:
        return await run_in_threadpool(output.configure, payload['enabled'],
                                       payload.get('name', 'Sakura'), payload.get('fps', 30))
    except ValueError as error:
        return JSONResponse({'error': str(error)}, 400)


@app.post('/api/ndi/frame')
async def ndi_frame(request: Request, width: int, height: int):
    from ndi_output import output
    if not 2 <= width <= 2560 or width % 2 or not 1 <= height <= 2560:
        return JSONResponse({'error': 'Invalid NDI frame dimensions'}, 400)
    expected = width * height * 4
    pixels = bytearray()
    async for chunk in request.stream():
        if len(pixels) + len(chunk) > expected:
            return JSONResponse({'error': 'Frame exceeds expected size'}, 400)
        pixels.extend(chunk)
    try:
        output.submit(request.headers.get('x-ndi-session', ''), bytes(pixels), width, height)
        return {'ok': True, 'frames': output.sent}
    except ValueError as error:
        return JSONResponse({'error': str(error)}, 409)

@app.post('/api/spout/frame')
async def spout_frame(request: Request, width: int, height: int):
    from spout_output import output
    if not 1<=width<=2560 or not 1<=height<=2560:return JSONResponse({'error':'Invalid frame dimensions'},400)
    expected=width*height*4;pixels=bytearray()
    async for chunk in request.stream():
        if len(pixels)+len(chunk)>expected:return JSONResponse({'error':'Frame exceeds expected size'},400)
        pixels.extend(chunk)
    try:
        output.submit(request.headers.get('x-spout-session',''),bytes(pixels),width,height)
        return {'ok':True,'frames':output.sent}
    except ValueError as error:return JSONResponse({'error':str(error)},409)

@app.post('/api/media/save')
async def save_media_file(request: Request):
    """Store a canvas screenshot or WebM recording; names come from the server clock."""
    from datetime import datetime
    kind={'video/webm':('recordings','.webm',2*1024**3),'image/png':('screenshots','.png',64*1024**2)}.get(
        request.headers.get('content-type','').split(';')[0].strip())
    if kind is None:return JSONResponse({'error':'Send a WebM recording or a PNG screenshot.'},400)
    name,suffix,limit=kind
    folder=BASE_DIR/name
    try:folder.mkdir(exist_ok=True)
    except OSError as exc:return JSONResponse({'error':f'Saving failed: {exc}'},500)
    stamp=datetime.now().strftime('%Y-%m-%d %H.%M.%S')
    path=folder/f'sakura-{stamp}{suffix}'
    counter=1
    while path.exists():path=folder/f'sakura-{stamp}-{counter}{suffix}';counter+=1
    size=0
    too_big=False
    try:
        with path.open('wb') as handle:
            async for chunk in request.stream():
                size+=len(chunk)
                if size>limit:
                    too_big=True
                    break
                handle.write(chunk)
    except OSError as exc:
        path.unlink(missing_ok=True)
        return JSONResponse({'error':f'Saving failed: {exc}'},500)
    if too_big or not size:
        path.unlink(missing_ok=True)
        return JSONResponse({'error':'The file is larger than the save limit.' if too_big else 'The media file is empty.'},413 if too_big else 400)
    return {'saved':str(path),'folder':name,'bytes':size}

@app.post('/api/tracking/mode')
async def set_tracking_mode(payload: dict):
    global stt, stt_task
    enabled = payload.get('enabled')
    if type(enabled) is not bool:
        return JSONResponse({'error': 'enabled must be true or false'}, 400)
    if EDITION=='vtuber' and not enabled:
        return JSONResponse({'error':'Sakura VTuber stays in tracking mode.','tracking_only':True},409)
    if not hasattr(app.state, 'tracking_mode_lock'):
        app.state.tracking_mode_lock = asyncio.Lock()
    async with app.state.tracking_mode_lock:
        setup=getattr(app.state,'local_setup',None)
        if setup is not None and not setup.done():await asyncio.shield(setup)
        if enabled:
            if getattr(app.state, 'ai_unloaded', False):
                return {'ok': True, 'tracking_only': True}
            app.state.tracking_only = True
            if llm:
                llm.tracking_only = True
            from rvc_manager import stop_rvc_service
            from live_chat import chat as youtube_inbox
            await run_in_threadpool(stop_rvc_service)
            await run_in_threadpool(youtube_inbox.stop)
            # Finish startup work before unloading, so a late warmup cannot
            # put Qwen back into VRAM after the switch.
            warmup = getattr(app.state, 'llm_warmup', None)
            if warmup and not warmup.done():
                await asyncio.shield(warmup)
            if stt_task and not stt_task.done():
                await asyncio.shield(stt_task)
            stt = None
            stt_task = None
            if llm and (llm.provider=='ollama' or getattr(llm,'local_runtime_used',False)):
                def unload():
                    import requests
                    with llm._lock:
                        # A refused connection means there is no resident runtime
                        # to unload (common for Gemini-only installations).
                        try:
                            probe = requests.get(llm.base_url + '/api/tags', timeout=(2, 5))
                            probe.raise_for_status()
                        except requests.ConnectionError as exc:
                            import errno
                            chain, seen = [exc], set()
                            while chain:
                                error = chain.pop()
                                if id(error) in seen:
                                    continue
                                seen.add(id(error))
                                if getattr(error, 'errno', None) in (errno.ECONNREFUSED, 10061):
                                    return
                                chain.extend(value for value in (getattr(error, '__cause__', None),
                                    getattr(error, '__context__', None), getattr(error, 'reason', None),
                                    *getattr(error, 'args', ())) if isinstance(value, BaseException))
                            raise
                        for model in {llm.model, llm.vision_model}:
                            response = requests.post(llm.base_url + '/api/generate',
                                json={'model': model, 'keep_alive': 0, 'stream': False}, timeout=(3, 120))
                            if response.status_code != 404:
                                response.raise_for_status()
                try:
                    await run_in_threadpool(unload)
                except Exception:
                    # Remain paused and report failure rather than pretending
                    # tracking is AI-free while Qwen may still be resident.
                    return JSONResponse({'error': 'AI was paused, but the local model could not be unloaded. Check the local runtime and retry.',
                        'tracking_only': True}, 503)
            save_settings({'vtuber_tracking_only': True})
            app.state.ai_unloaded = True
            return {'ok': True, 'tracking_only': True}
        if llm:
            llm.tracking_only = False
            cfg = get_settings()
            try:
                if cfg['llm_provider']=='ollama':
                    await run_in_threadpool(llm.configure_local, cfg['ollama_model'], cfg['ollama_models_folder'],
                        cfg['gemini_fallback_enabled'], cfg['ollama_context'], cfg['local_timeout'])
            except (ValueError, OSError) as exc:
                llm.tracking_only = True
                return JSONResponse({'error': str(exc), 'tracking_only': True}, 503)
            app.state.llm_warmup = asyncio.create_task(warmup_game_local())
        app.state.tracking_only = False
        app.state.ai_unloaded = False
        await sync_selected_rvc_service()
        save_settings({'vtuber_tracking_only': False})
        return {'ok': True, 'tracking_only': False}

@app.get('/api/tracking/mode')
async def tracking_mode_status():
    return {'tracking_only': getattr(app.state, 'tracking_only', False),
            'startup_mode': getattr(app.state, 'startup_mode', '')}

@app.post('/api/chat-reader/connect')
async def connect_chat_reader(payload: dict):
    if not getattr(app.state, 'tracking_only', False):
        return JSONResponse({'error': 'Chat Reader is available in VTuber mode.'}, 409)
    return await connect_vtuber(payload)

@app.post('/api/chat-reader/speak')
async def speak_chat_reader(payload: dict):
    if not getattr(app.state, 'tracking_only', False):
        return JSONResponse({'error': 'Chat Reader is available in VTuber mode.'}, 409)
    text = payload.get('text', '')
    if not isinstance(text, str) or not text.strip() or len(text) > 600:
        return JSONResponse({'error': 'Invalid chat message.'}, 400)
    # Read verbatim using the selected voice; never invoke an LLM or STT.
    import copy
    from tts import TextToSpeech
    voice = copy.copy(tts) if tts else TextToSpeech()
    if not tts:
        voice.set_voice_preset(get_settings().get('selected_voice','kokoro_af_heart'))
    try:
        path = await voice.speak_to_file_async(text)
        if not path:
            return JSONResponse({'error': 'The selected voice did not produce audio.'}, 503)
        return {'audio': f'/audio/{os.path.basename(path)}'}
    except Exception as exc:
        return JSONResponse({'error': str(exc)}, 503)

# Same-origin UI needs no cross-origin API grants.


# ── static files ───────────────────────────────────────────────
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/audio", StaticFiles(directory=str(AUDIO_DIR)), name="audio")

@app.get('/api/assistant-tools/capabilities')
async def assistant_capabilities():
    from assistant_tools import capabilities
    return {'capabilities':capabilities()}

@app.get('/api/assistant-tools/workflow/{identifier}')
async def assistant_workflow_state(identifier: str):
    """Progress for a sequence started without blocking the reply."""
    from assistant_tools import run_state
    run = run_state(identifier)
    if run is None: return JSONResponse({'error':'Unknown action sequence.'}, 404)
    return {'id':run['id'],'status':run['status'],'cancel_requested':bool(run.get('cancel_requested')),
            'steps':[{'request':step.get('request'),'ok':bool(step.get('ok')),'reply':step.get('reply','')} for step in run['steps']]}

@app.get('/api/assistant-tools/status')
async def assistant_system_status():
    if not get_settings().get('computer_control_enabled',False):return JSONResponse({'error':'Enable computer access first.'},403)
    from system_tools import system_status
    try:return await run_in_threadpool(system_status)
    except (OSError,RuntimeError) as error:return JSONResponse({'error':str(error)},503)


@app.post('/api/game-mode/cloud-fallback')
async def game_mode_cloud_fallback(payload: dict):
    """Temporarily route Game Mode replies to the saved cloud provider under VRAM pressure."""
    if type(payload.get('active')) is not bool:
        return JSONResponse({'error': 'active must be true or false.'}, 400)
    if not llm or getattr(app.state, 'tracking_only', False):
        return JSONResponse({'error': 'AI replies are unavailable in this mode.'}, 409)
    cfg = get_settings()
    active = payload['active']
    try:
        if active:
            if cfg.get('game_cloud_auto_enabled') is False:
                return {'ok':True,'active':False,'reason':'Automatic game cloud fallback is disabled.'}
            if cfg.get('llm_provider') != 'ollama' or getattr(llm,'provider','')=='strata':
                return {'ok': True, 'active': False, 'reason': 'Local LLM is not selected.'}
            provider = cfg.get('last_cloud_provider', 'gemini')
            if provider == 'gemini':
                key = get_gemini_key()
                if not key:
                    return {'ok': True, 'active': False, 'reason': 'No saved Gemini key is available.'}
                # Switching replies alone would leave Ollama resident in VRAM.
                # Unload its active models first so the fallback frees GPU memory.
                await run_in_threadpool(_unload_game_local_models)
                llm.announce_switch('Switching to gemini in the cloud, because the game needs the graphics memory.')
                await run_in_threadpool(llm.configure_provider, 'gemini', cfg.get('gemini_model', 'gemini-flash-latest'), key)
            else:
                from cloud_api import PROVIDERS
                from credentials import get_cloud_key
                if provider not in PROVIDERS:
                    return {'ok': True, 'active': False, 'reason': 'No saved cloud provider is configured.'}
                endpoint = cfg.get('cloud_endpoint', '')
                key = get_cloud_key(provider, endpoint)
                if not key:
                    return {'ok': True, 'active': False, 'reason': f'No saved {provider} key is available.'}
                await run_in_threadpool(_unload_game_local_models)
                llm.announce_switch(f'Switching to {provider} in the cloud, because the game needs the graphics memory.')
                await run_in_threadpool(llm.configure_cloud, provider, cfg.get('cloud_model', ''), key, endpoint, cfg.get('cloud_vision', False))
            app.state.game_cloud_fallback_active = True
            app.state.game_cloud_fallback_provider = provider
            return {'ok': True, 'active': True, 'provider': provider}

        if getattr(app.state, 'game_cloud_fallback_active', False):
            fallback_provider = getattr(app.state, 'game_cloud_fallback_provider', '')
            # If the user changed providers in Settings while Game Mode was
            # active, preserve that newer choice instead of forcing local.
            if cfg.get('llm_provider') == 'ollama' and getattr(llm, 'provider', '') == fallback_provider:
                if getattr(app.state,'game_model_active',False):
                    from game_startup import snapshot,decision
                    game=await run_in_threadpool(snapshot)
                    headroom=decision(cfg,{**game,'detected':True})
                    if headroom['blocked']:
                        return {'ok':True,'active':True,'provider':fallback_provider,'reason':headroom['reason']}
                model_name = (cfg.get('game_ollama_model') if getattr(app.state,'game_model_active',False) else '') or cfg.get('ollama_model', OLLAMA_MODEL)
                from model_selection import label_of
                llm.announce_switch(f'Switching back to {label_of(model_name)} on this PC.')
                await run_in_threadpool(llm.configure_local, model_name,
                    cfg.get('ollama_models_folder', ''), cfg.get('gemini_fallback_enabled', False),
                    cfg.get('ollama_context', 4096), cfg.get('local_timeout', 20))
            app.state.game_cloud_fallback_active = False
            app.state.game_cloud_fallback_provider = ''
            llm.game_resource_hold=''
            return {'ok': True, 'active': False, 'provider': getattr(llm, 'provider', cfg.get('llm_provider'))}
        return {'ok': True, 'active': False, 'provider': getattr(llm, 'provider', cfg.get('llm_provider'))}
    except (ValueError, OSError, RuntimeError) as error:
        return JSONResponse({'error': str(error)}, 503)


def _unload_game_local_models():
    if not llm or llm.provider != 'ollama' or not getattr(llm, 'base_url', ''):
        return
    import requests
    with llm._lock:
        try:
            probe = requests.get(llm.base_url + '/api/tags', timeout=(2, 5))
            probe.raise_for_status()
        except requests.RequestException as error:
            # A stopped/unavailable Ollama server has no resident model to free.
            chain, seen = [error], set()
            import errno
            while chain:
                item = chain.pop()
                if id(item) in seen: continue
                seen.add(id(item))
                if isinstance(error, requests.ConnectionError) and getattr(item, 'errno', None) in (errno.ECONNREFUSED, 10061): return
                chain.extend(value for value in (getattr(item, '__cause__', None),
                    getattr(item, '__context__', None), getattr(item, 'reason', None),
                    *getattr(item, 'args', ())) if isinstance(value, BaseException))
            raise RuntimeError('Could not contact the local model runtime to free VRAM.') from None
        for model_name in {getattr(llm, 'model', ''), getattr(llm, 'vision_model', '')} - {''}:
            if model_name.startswith('sakura-native:'):
                continue
            try:
                response = requests.post(llm.base_url + '/api/generate',
                    json={'model': model_name, 'keep_alive': 0, 'stream': False}, timeout=(3, 30))
                if response.status_code != 404:
                    response.raise_for_status()
            except requests.RequestException:
                raise RuntimeError('Could not unload the local model to free VRAM. Staying on local AI.') from None

@app.get('/api/assistant-tools/runs')
async def assistant_runs():
    from assistant_tools import runs
    return {'runs':runs()}

@app.post('/api/assistant-tools/cancel')
async def assistant_cancel_run(payload:dict):
    from assistant_tools import cancel_run
    return {'cancelled':cancel_run(payload.get('id'))}

@app.post('/api/assistant-tools/device')
async def assistant_device_action(payload:dict):
    cfg=get_settings();kind=payload.get('action');remote=payload.get('phone') is True
    if kind in ('clipboard.read','clipboard.write'):
        if not cfg.get('phone_clipboard_enabled',False):return JSONResponse({'error':'Enable phone clipboard sharing on the PC first.'},403)
        from native_clipboard import read_text,copy_text
        try:
            if kind=='clipboard.read':return {'ok':True,'text':await run_in_threadpool(read_text)}
            return {'ok':True,**await run_in_threadpool(copy_text,payload.get('text'))}
        except (ValueError,RuntimeError,OSError) as error:return JSONResponse({'error':str(error)},400)
    if not cfg.get('computer_control_enabled',False) or (remote and not cfg.get('phone_system_access_enabled',False)):
        return JSONResponse({'error':'Enable computer access and the requested phone PC-tools permission first.'},403)
    if kind not in ('system.status','audio.volume'):return JSONResponse({'error':'Unsupported device action.'},400)
    from assistant_tools import execute
    args={}
    if kind=='audio.volume':
        operation=payload.get('operation','get')
        if operation not in ('get','set','up','down','mute','unmute'):return JSONResponse({'error':'Unsupported volume action.'},400)
        value=payload.get('value')
        if operation=='set' and (type(value) not in (int,float) or not 0<=value<=100):return JSONResponse({'error':'Choose volume from 0 to 100.'},400)
        args={'action':operation,'value':value}
    try:return await run_in_threadpool(execute,kind,args)
    except (OSError,ValueError,RuntimeError) as error:return JSONResponse({'error':str(error)},503)

@app.post('/api/mobile/tracking-control')
async def mobile_tracking_control(request: Request, payload:dict):
    if not _started_locally(request):
        return JSONResponse({'error':'Phone tracking can only be controlled from this computer.'},403)
    from mobile_link import link
    try:return link.control_tracking(payload)
    except ValueError as error:return JSONResponse({'error':str(error)},409)

@app.get('/api/hotkey-deck')
async def hotkey_deck_info():
    from hotkey_deck import read
    return await run_in_threadpool(read,BASE_DIR)

@app.post('/api/hotkey-deck')
async def hotkey_deck_save(payload:dict):
    from hotkey_deck import configure
    try:return await run_in_threadpool(configure,BASE_DIR,payload)
    except ValueError as error:return JSONResponse({'error':str(error)},400)

@app.get('/api/hotkey-deck/scenes')
async def hotkey_deck_scenes(request: Request):
    if not _started_locally(request):
        return JSONResponse({'error': 'Open OBS controls from this app.'}, 403)
    from hotkey_deck import obs_request
    try:return await run_in_threadpool(obs_request,BASE_DIR,'GetSceneList')
    except ValueError as error:return JSONResponse({'error':str(error)},400)

@app.get('/api/mobile/link')
async def mobile_link_info(request: Request):
    if not _started_locally(request):return JSONResponse({'error':'The phone link details can only be read from this computer.'},403)
    from mobile_link import link
    return link.info()

@app.post('/api/mobile/link')
async def mobile_link_toggle(request: Request, payload:dict):
    from mobile_link import link
    if not _started_locally(request):return JSONResponse({'error':'Phone pairing can only be changed from this computer.'},403)
    if payload.get('stop_desktop') is True:
        link.desktop.revoke()
        return link.info()
    if payload.get('forget'):return link.forget_device(str(payload['forget']))
    if payload.get('forget_all'):
        save_settings({'phone_link_enabled':False})
        return link.forget_all()
    if payload.get('new'):return link.new_pairing_code()
    save_settings({'phone_link_enabled':bool(payload.get('enabled'))})
    if payload.get('enabled'):return link.start(gui_server.port)
    link.stop();return link.info()

@app.post('/api/mobile/model')
async def mobile_model_transfer(request: Request, payload:dict):
    from mobile_link import link
    if not _started_locally(request):
        return JSONResponse({'error':'Models can only be sent to the phone from this computer.'},403)
    try:return {'ok':True,'model':await run_in_threadpool(link.stage_model,payload.get('model',''),str(payload.get('request_id','')) or None)}
    except (ValueError,OSError) as error:return JSONResponse({'error':str(error)},400)

@app.post('/api/mobile/poll')
async def mobile_link_poll(request: Request, payload:dict):
    from mobile_link import link
    if not _started_locally(request):
        return JSONResponse({'error':'The phone link can only be read from this computer.'},403)
    return link.poll(payload)

@app.post('/api/mobile/transfer-status')
async def mobile_transfer_status(request: Request, payload:dict):
    from mobile_link import link
    if not _started_locally(request):
        return JSONResponse({'error':'The phone transfer can only be updated from this computer.'},403)
    try:return link.transfer_result(str(payload.get('request_id','')),str(payload.get('status','')),str(payload.get('error','')))
    except ValueError as error:return JSONResponse({'error':str(error)},400)

@app.get('/api/mobile/transfer-status')
async def mobile_transfer_request_info(request: Request):
    if not _started_locally(request):
        return JSONResponse({'error':'The phone transfer can only be read from this computer.'},403)
    from mobile_link import link
    return {'enabled':link.enabled,'request':link.transfer_request,'queued':len(link.model_queue)}


# ── smart 3D model & texture route ─────────────────────────────
def _model_asset_response(path):
    return FileResponse(str(path), headers={
        'Content-Security-Policy': "sandbox; default-src 'none'; base-uri 'none'; form-action 'none'",
        'X-Content-Type-Options': 'nosniff',
        'X-Frame-Options': 'DENY',
    })


@app.get("/models/{file_path:path}")
async def serve_model_file(file_path: str, fallback: str = "", strict_texture: bool = False) :
    """
    Intelligently serve PMX models and textures.
    Handles URL-encoded paths, Windows backslashes, textures.json mapping,
    and automatic fallback across image extensions (.png, .jpg, .bmp, .tga).
    """
    import urllib.parse
    cleaned = urllib.parse.unquote(file_path).strip("/\\")
    norm = cleaned.replace("\\", "/")

    # Older saved model URLs remain valid after organizing the library.
    if norm.split('/')[0].lower() not in {'pmx', 'vrm', 'live2d'}:
        matches = [kind + '/' + norm for kind in ('pmx', 'vrm', 'live2d') if (MODELS_DIR / kind / norm).is_file() or (MODELS_DIR / kind / norm.split('/')[0]).is_dir()]
        if len(matches) == 1:
            norm = matches[0]

    # 1. Direct path check
    candidate = (MODELS_DIR / norm).resolve()
    boundary = MODELS_DIR.resolve()
    if candidate == boundary:
        return JSONResponse({"error": "Model file required"}, status_code=404)
    try:
        candidate.relative_to(boundary)
    except ValueError:
        return JSONResponse({"error": "Forbidden"}, status_code=403)

    if candidate.is_file():
        return _model_asset_response(candidate)

    # 2. Check if textures.json exists in this model's subfolder
    parts = norm.split("/")
    if len(parts) >= 2:
        model_folder = candidate.parent
        # Find the nearest model package, never another character's textures.
        while model_folder != boundary:
            if model_folder.is_dir() and any(p.suffix.lower() in {'.pmx', '.vrm'} for p in model_folder.iterdir() if p.is_file()):
                break
            model_folder = model_folder.parent
        if model_folder == boundary and not (boundary / 'textures.json').is_file():
            model_folder = candidate.parent
        sub_req = candidate.relative_to(model_folder).as_posix()
        tex_json = model_folder / "textures.json"
        if tex_json.is_file():
            try:
                import json
                meta = json.loads(tex_json.read_text(encoding="utf-8"))
                mapping = meta.get("textures", {})
                for src_key, target_rel in mapping.items():
                    norm_k = src_key.replace("\\", "/")
                    if norm_k == sub_req or src_key == sub_req or norm_k.lower() == sub_req.lower():
                        mapped_target = (model_folder / target_rel.replace("\\", "/")).resolve()
                        if mapped_target.is_relative_to(model_folder.resolve()) and mapped_target.is_file():
                            return _model_asset_response(mapped_target)
            except Exception:
                pass

        # 3. Check for alternative extensions (.png, .jpg, .bmp, .tga) in the same directory
        parent = candidate.parent
        stem = candidate.stem
        if parent.is_dir() and not strict_texture:
            for ext in [".png", ".jpg", ".jpeg", ".bmp", ".tga", ".webp"]:
                alt = parent / f"{stem}{ext}"
                if alt.is_file():
                    return _model_asset_response(alt)

        req_filename = Path(norm).name

        # 5. Recover only an unambiguous filename within this package.
        if model_folder != boundary and model_folder.is_dir() and req_filename:
            matches = [f for f in model_folder.rglob('*') if f.is_file() and f.name.lower() == req_filename.lower()]
            if len(matches) == 1:
                return _model_asset_response(matches[0])

        # 6. Fallback: return 1x1 transparent PNG for missing image/texture files
        #    so MMDLoader doesn't abort the entire model load on a 404 texture
        _IMG_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tga", ".webp", ".spa", ".sph", ".dds"}
        if candidate.suffix.lower() in _IMG_EXTS:
            import io
            from PIL import Image
            # Missing diffuse textures must not punch invisible holes through
            # clothes/body. Missing additive/multiply shine maps need neutral
            # black/white respectively, so they cannot bleach the character.
            color = (255, 255, 255, 255) if fallback == 'white' else (0, 0, 0, 255) if fallback == 'black' else (0, 0, 0, 0)
            buffer = io.BytesIO()
            Image.new('RGBA', (1, 1), color).save(buffer, format='PNG')
            return Response(content=buffer.getvalue(), media_type='image/png', headers={'X-Sakura-Asset-Fallback': 'missing'})

    return JSONResponse({"error": f"File not found: {norm}"}, status_code=404)


# ── opt-in VTuber Collab model packages ──────────────────────────
_COLLAB_MODEL_ROOT = Path(tempfile.gettempdir()) / 'sakura-collab-models'
_COLLAB_MODEL_ROOT.mkdir(parents=True, exist_ok=True)
_COLLAB_PACKAGE_MAX_BYTES = 300 * 1024 * 1024
_COLLAB_PACKAGE_MAX_FILES = 150


@app.post('/api/collab/package')
async def collab_model_package(payload: dict):
    """Create a bounded archive of the currently selected model's folder."""
    import io, zipfile, urllib.parse
    try:
        relative = urllib.parse.unquote(str(payload.get('path') or '')).replace('\\', '/').strip('/')
        if not relative or any(part in {'', '.', '..'} for part in relative.split('/')):
            return JSONResponse({'error': 'Choose a valid model path.'}, 400)
        source = (MODELS_DIR / relative).resolve()
        source.relative_to(MODELS_DIR.resolve())
        if not source.is_file() or source.suffix.lower() not in {'.pmx', '.vrm', '.json'}:
            return JSONResponse({'error': 'The selected file is not a supported avatar model.'}, 400)
        folder = source.parent
        files = sorted(p for p in folder.rglob('*') if p.is_file() and not p.is_symlink() and '__MACOSX' not in p.parts and not p.name.startswith('._'))
        if len(files) > _COLLAB_PACKAGE_MAX_FILES:
            return JSONResponse({'error': f'Model package has more than {_COLLAB_PACKAGE_MAX_FILES} files.'}, 413)
        total = sum(p.stat().st_size for p in files)
        if total > _COLLAB_PACKAGE_MAX_BYTES:
            return JSONResponse({'error': 'Model package exceeds the 300 MB collab limit.'}, 413)
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
            for path in files:
                archive.write(path, path.relative_to(folder).as_posix())
        if output.tell() > _COLLAB_PACKAGE_MAX_BYTES:
            return JSONResponse({'error': 'Compressed model package exceeds the 300 MB collab limit.'}, 413)
        entry = source.relative_to(folder).as_posix()
        return Response(output.getvalue(), media_type='application/zip', headers={
            'X-Sakura-Collab-Entry': urllib.parse.quote(entry, safe='/'),
            'X-Sakura-Collab-Name': urllib.parse.quote(source.name, safe=''),
            'Content-Disposition': 'attachment; filename="sakura-avatar.zip"',
        })
    except (ValueError, OSError) as exc:
        return JSONResponse({'error': f'Could not package the selected model: {exc}'}, 400)


@app.post('/api/collab/import')
async def collab_import_model(request: Request):
    """Receive an invited peer's explicitly shared avatar into a temp folder."""
    import io, secrets, zipfile, urllib.parse
    try:
        body = await request.body()
        if not body or len(body) > _COLLAB_PACKAGE_MAX_BYTES:
            return JSONResponse({'error': 'The transferred model package is empty or exceeds 300 MB.'}, 413)
        entry = urllib.parse.unquote(str(request.headers.get('x-sakura-collab-entry', ''))).replace('\\', '/').strip('/')
        if not entry or any(part in {'', '.', '..'} for part in entry.split('/')):
            return JSONResponse({'error': 'The model package entry is invalid.'}, 400)
        try:
            archive = zipfile.ZipFile(io.BytesIO(body))
        except zipfile.BadZipFile:
            return JSONResponse({'error': 'The transferred model package is not a valid ZIP.'}, 400)
        infos = [item for item in archive.infolist() if not item.is_dir()]
        if len(infos) > _COLLAB_PACKAGE_MAX_FILES:
            return JSONResponse({'error': 'The model package contains too many files.'}, 413)
        if sum(item.file_size for item in infos) > 600 * 1024 * 1024:
            return JSONResponse({'error': 'The uncompressed model package exceeds the 600 MB limit.'}, 413)
        if entry not in {item.filename for item in infos}:
            return JSONResponse({'error': 'The model entry file is missing from the package.'}, 400)
        safe_infos=[];seen=set()
        for item in infos:
            name=item.filename.replace('\\', '/')
            if Path(name).suffix.lower() in {'.html', '.htm', '.xhtml', '.js', '.mjs'}:
                return JSONResponse({'error': 'Executable web files are not model assets.'}, 400)
            if name.startswith('/') or any(part in {'', '.', '..'} for part in name.split('/')):
                return JSONResponse({'error': 'Unsafe path in transferred model package.'}, 400)
            if name in seen:
                return JSONResponse({'error': 'Duplicate path in transferred model package.'}, 400)
            seen.add(name);safe_infos.append((item,name))
        token = secrets.token_urlsafe(18)
        destination = (_COLLAB_MODEL_ROOT / token).resolve()
        destination.mkdir(parents=True, exist_ok=False)
        for item,name in safe_infos:
            target = (destination / name).resolve()
            target.relative_to(destination)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as source, target.open('wb') as output:
                import shutil
                shutil.copyfileobj(source, output, 1024 * 1024)
        return {'ok': True, 'model_url': f'/collab-models/{token}/' + '/'.join(urllib.parse.quote(part) for part in entry.split('/'))}
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        return JSONResponse({'error': f'Could not import the shared model: {exc}'}, 400)


@app.get('/collab-models/{token}/{file_path:path}')
async def collab_model_file(token: str, file_path: str):
    import re, urllib.parse
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,40}', token):
        return JSONResponse({'error': 'Invalid temporary model session.'}, 404)
    relative = urllib.parse.unquote(file_path).replace('\\', '/').strip('/')
    if not relative or any(part in {'', '.', '..'} for part in relative.split('/')):
        return JSONResponse({'error': 'Invalid model asset path.'}, 400)
    root = (_COLLAB_MODEL_ROOT / token).resolve()
    target = (root / relative).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return JSONResponse({'error': 'Forbidden'}, 403)
    if not target.is_file():
        return JSONResponse({'error': 'Shared model asset not found.'}, 404)
    return _model_asset_response(target)


@app.delete('/api/collab/import/{token}')
async def collab_remove_import(token: str):
    import re, shutil
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,40}', token):
        return JSONResponse({'error': 'Invalid temporary model session.'}, 404)
    root = _COLLAB_MODEL_ROOT.resolve()
    target = (_COLLAB_MODEL_ROOT / token).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return JSONResponse({'error': 'Forbidden'}, 403)
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=True)
    return {'ok': True}


# ── routes ─────────────────────────────────────────────────────
@app.get("/")
async def index():
    # A visited page must not frame the desktop UI and click its controls.
    from app_branding import edition_html
    return Response(edition_html((STATIC_DIR/'index.html').read_text(encoding='utf-8-sig'),EDITION),media_type='text/html',headers={'X-Frame-Options':'SAMEORIGIN','Cache-Control':'no-store'})


@app.get("/api/identity")
async def identity():
    return {"application": "sakura-anime-assistant", 'edition':EDITION,'installation':INSTALLATION_ID}


@app.get("/api/status")
async def status():
    return {
        "ok": await run_in_threadpool(llm.is_available) if llm else False,
        "model": (llm.gemini_model if llm.provider=='gemini' else llm.model if llm.provider=='ollama' else llm.cloud_model) if llm else OLLAMA_MODEL,
        "provider": llm.provider if llm else "ollama",
        "stt": stt is not None,
        'game_startup':getattr(app.state,'startup_game',{}),
        'local_ai_paused':getattr(llm,'game_resource_hold','') if llm and llm.provider=='ollama' else '',
        'game_cloud_fallback_active':getattr(app.state,'game_cloud_fallback_active',False),
        'switch_notice':llm.pending_switch_notice() if llm else '',
        'switch_notice_id':getattr(llm,'switch_notice_id',0),
    }


from cursor_stream import install_cursor_stream
install_cursor_stream(app)
from plugin_api import install_plugin_api
install_plugin_api(app)


@app.get('/api/cursor')
async def screen_cursor_position():
    from screen_cursor import position
    return position() or {}


@app.post('/api/renderer/ready')
async def renderer_ready():
    global stt_task
    if getattr(app.state,'renderer_ready',False):return {'ok':True}
    app.state.renderer_ready=True
    if getattr(app.state,'rvc_startup_pending',False):
        app.state.rvc_startup_pending=False
        async def start_saved_voice():
            try:await sync_selected_rvc_service()
            except RuntimeError as error:print(f'  RVC startup: {error}',flush=True)
        app.state.rvc_startup=asyncio.create_task(start_saved_voice())
    if llm and not getattr(app.state,'tracking_only',False) and getattr(llm,'provider',None)=='ollama':
        # The player signals readiness after avatar uploads. Reuse the in-flight
        # game/VRAM check and start immediately, even if chat is still opening.
        if getattr(app.state,'llm_warmup',None) is None:
            app.state.llm_warmup=asyncio.create_task(warmup_game_local(reuse_startup_setup=True))
        if (stt is None and stt_task is None and stt_loader and EDITION != 'vtuber'
                and (BASE_DIR/'use-ssd-cache.flag').is_file()):
            async def prepare_cached_mic():
                setup = getattr(app.state, 'local_setup', None)
                if setup is not None:
                    await asyncio.shield(setup)
                if (getattr(app.state, 'tracking_only', False) or getattr(app.state, 'game_model_active', False)
                        or not llm or llm.provider != 'ollama' or getattr(llm, 'game_resource_hold', '')):
                    return
                await asyncio.to_thread(stt_loader, True)
            stt_task = asyncio.create_task(prepare_cached_mic())
    return {'ok':True}


@app.post('/api/models/texture-check')
async def check_model_textures(payload: dict):
    paths = payload.get('paths', [])
    if not isinstance(paths, list) or len(paths) > 2048 or any(not isinstance(p, str) for p in paths):
        return JSONResponse({'error': 'Provide a list of model texture paths.'}, 400)
    optional_paths = payload.get('optional_paths', [])
    if not isinstance(optional_paths, list) or any(not isinstance(p, str) or p not in paths for p in optional_paths):
        return JSONResponse({'error': 'Optional texture paths must be included in paths.'}, 400)
    missing = []
    for path in dict.fromkeys(paths):
        response = await serve_model_file(path)
        if response.status_code != 200 or response.headers.get('X-Sakura-Asset-Fallback') == 'missing':
            missing.append(path)
    optional = set(optional_paths)
    required_missing = [path for path in missing if path not in optional]
    return {'missing': missing, 'required_missing': required_missing,
            'optional_missing': [path for path in missing if path in optional],
            'checked': len(set(paths)), 'reference': 'Check missing diffuse references in PMX Editor before appearance repairs' if required_missing else ''}


@app.get('/api/models/bone-repairs')
async def get_model_bone_repairs(model: str):
    from model_repairs import read_repairs
    try:return await run_in_threadpool(read_repairs, MODELS_DIR, model)
    except (ValueError, TypeError, OSError) as exc:return JSONResponse({'error':str(exc)},400)


@app.post('/api/models/bone-repairs')
async def save_model_bone_repairs(payload: dict):
    from model_repairs import write_repairs
    try:return await run_in_threadpool(write_repairs, MODELS_DIR, payload.get('model'), payload.get('repairs'))
    except (ValueError, TypeError, OSError) as exc:return JSONResponse({'error':str(exc)},400)

_unity_linked_texture_model = None


def _pmx_texture_package(model: str):
    if isinstance(model, str) and model.startswith('@linked-pmx/') and _unity_linked_texture_model:
        return _unity_linked_texture_model(model)
    if not isinstance(model, str):
        raise ValueError('Choose an existing PMX model inside the models folder.')
    package = (MODELS_DIR / model).resolve()
    if not package.is_relative_to(MODELS_DIR.resolve()) or package.suffix.lower() != '.pmx' or not package.is_file():
        raise ValueError('Choose an existing PMX model inside the models folder.')
    return package


@app.post('/api/models/texture-diagnose')
async def diagnose_pmx_textures(payload: dict):
    """Resolve only this package's references; never guess a different image."""
    import json
    from pmx_texture_repair import PackageTextures, TEXTURE_EXTENSIONS, package_path
    try:
        package = _pmx_texture_package(payload.get('model', ''))
        recovery = PackageTextures(package)
        slots = payload.get('slots')
        if not isinstance(slots, list) or len(slots) > 2048:
            raise ValueError('Provide at most 2048 texture slots.')
        results = []
        mapping_file = package_path(package.parent, 'textures.json')
        mapping = json.loads(mapping_file.read_text(encoding='utf-8-sig')).get('textures', {}) if mapping_file.is_file() else {}
        image_extensions = TEXTURE_EXTENSIONS
        for item in slots:
            if not isinstance(item, dict):
                raise ValueError('Choose valid texture slots.')
            index, slot, reference = item.get('material'), item.get('slot'), item.get('reference')
            if type(index) is not int or not 0 <= index < 4096 or slot not in {'diffuse', 'sphere', 'toon'} or not isinstance(reference, str) or len(reference) > 1024:
                raise ValueError('Choose valid texture slots.')
            reference = reference.replace('\\', '/')
            if reference.startswith('/') or ':' in reference or '..' in reference.split('/'):
                raise ValueError('Texture paths must stay inside the model package.')
            result = {'material': index, 'slot': slot, 'reference': reference}
            try:
                candidate = package_path(package.parent, reference)
                if not reference or candidate.suffix.lower() not in image_extensions:
                    raise ValueError('Choose a supported texture inside the model package.')
                alias = next((value for key, value in mapping.items()
                              if key.replace(chr(92), '/').casefold() == reference.casefold()), None)
                if alias is not None:
                    candidate = package_path(package.parent, alias)
                elif slot == 'diffuse' and not candidate.is_file() and candidate.parent.is_dir():
                    alternatives = [candidate.with_suffix(ext) for ext in ('.png', '.jpg', '.jpeg', '.bmp', '.tga', '.dds')]
                    alternatives = [path for path in alternatives if path.is_file()]
                    if len(alternatives) == 1:
                        candidate = package_path(package.parent, alternatives[0].relative_to(package.parent))
                if candidate.is_file():
                    result.update(await run_in_threadpool(recovery.inspect, candidate))
                    result['resolved'] = candidate.relative_to(package.parent).as_posix()
                    if result['status'] == 'ok' and result['resolved'] != reference:
                        result['status'] = 'repairable'
                else:
                    result.update(status='missing', message='Texture is missing. Select a replacement.')
                if result['status'] in {'missing', 'invalid'}:
                    recovered = await run_in_threadpool(recovery.recover, reference)
                    if recovered:
                        result.update(recovered)
            except (ValueError, TypeError, OSError) as exc:
                result.update(status='invalid', message=str(exc))
            results.append(result)
        return {'slots': results}
    except (ValueError, TypeError, OSError) as exc:
        return JSONResponse({'error': str(exc)}, 400)


@app.get('/api/models/texture-options')
async def pmx_texture_options(model: str):
    try:
        package = _pmx_texture_package(model)
        from pmx_texture_repair import TEXTURE_EXTENSIONS, package_path
        textures = []
        for count, path in enumerate(package.parent.rglob('*')):
            if count >= 10000:
                raise ValueError('Model folder exceeds the 10,000-entry texture search limit.')
            if path.suffix.lower() not in TEXTURE_EXTENSIONS or not path.is_file():
                continue
            relative = path.relative_to(package.parent)
            try:
                package_path(package.parent, relative)
            except ValueError:
                continue
            textures.append(relative.as_posix())
        return {'textures': sorted(textures)}
    except (ValueError, OSError) as exc:
        return JSONResponse({'error': str(exc)}, 400)


@app.post('/api/models/texture-material')
async def save_pmx_material_texture(payload: dict):
    import json
    from pmx_texture_repair import inspect_image, package_path, TEXTURE_EXTENSIONS
    from tempfile import NamedTemporaryFile
    try:
        package = _pmx_texture_package(payload.get('model', ''))
        index, slot, target = payload.get('material'), payload.get('slot'), payload.get('texture')
        if type(index) is not int or not 0 <= index < 4096 or slot not in {'diffuse', 'sphere', 'toon'}:
            raise ValueError('Choose a valid material and texture slot.')
        if target is not None:
            if not isinstance(target, str):
                raise ValueError('Choose a texture file.')
            file = package_path(package.parent, target)
            if not file.is_file() or file.suffix.lower() not in TEXTURE_EXTENSIONS:
                raise ValueError('Texture must be an image inside this model folder.')
            result = await run_in_threadpool(inspect_image, file)
            if result['status'] != 'ok':
                raise ValueError(result['message'])
            target = file.relative_to(package.parent).as_posix()
        mapping_file = package_path(package.parent, 'textures.json')
        data = json.loads(mapping_file.read_text(encoding='utf-8-sig')) if mapping_file.exists() else {}
        materials = data.setdefault('materials', {}).setdefault(package.name, {})
        material = materials.setdefault(str(index), {})
        if target is None:
            material.pop(slot, None)
        else:
            material[slot] = target
        # Preserve existing reference repairs and other models' overrides.
        with NamedTemporaryFile(dir=package.parent, suffix='.tmp', mode='w', encoding='utf-8', delete=False) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.close()
                temporary.replace(mapping_file)
            finally:
                temporary.unlink(missing_ok=True)
        return {'saved': True}
    except (ValueError, TypeError, OSError) as exc:
        return JSONResponse({'error': str(exc)}, 400)


@app.post('/api/backup/create')
async def backup_create(request: Request, payload: dict):
    if not _started_locally(request):
        return JSONResponse({'error': 'Encrypted backups can only be created from this computer.'}, 403)
    from encrypted_backup import create
    raw = str(payload.get('path', '')).strip()
    password = payload.get('password', '')
    if not raw or not raw.lower().endswith('.sakurabak'):
        return JSONResponse({'error': 'Choose a new backup filename ending in .sakurabak.'}, 400)
    target = Path(raw).expanduser()
    try:
        if not target.is_absolute() or not target.parent.is_dir() or target.exists():
            return JSONResponse({'error': 'Choose a new absolute backup path in an existing folder; existing files are not overwritten.'}, 400)
        return await run_in_threadpool(create, Path(__file__).resolve().parent, target, password)
    except (ValueError, OSError) as error:
        return JSONResponse({'error': str(error)}, 400)


@app.post('/api/backup/restore')
async def backup_restore(request: Request, payload: dict):
    if not _started_locally(request):
        return JSONResponse({'error': 'Encrypted backups can only be restored from this computer.'}, 403)
    from encrypted_backup import restore
    raw = str(payload.get('backup', '')).strip()
    parent = Path(str(payload.get('parent', '')).strip()).expanduser()
    password = payload.get('password', '')
    if not raw or not Path(raw).is_file() or not parent.is_dir():
        return JSONResponse({'error': 'Choose an existing .sakurabak file and an existing restore folder.'}, 400)
    try:
        return await run_in_threadpool(restore, Path(raw), parent, password)
    except (ValueError, OSError) as error:
        return JSONResponse({'error': str(error)}, 400)


@app.get("/api/models")
async def list_models():
    """Scan the models/ directory for .pmx files and auto-sync textures if needed (up to 10 models)."""
    pmx_files = []
    for root, _dirs, files in os.walk(str(MODELS_DIR)):
        _dirs[:] = sorted(d for d in _dirs if d != '__MACOSX' and not d.startswith('.'))
        for f in sorted(files):
            if f.startswith('._'):
                continue
            if f.lower().endswith((".pmx", ".vrm")):
                rel = os.path.relpath(os.path.join(root, f), str(MODELS_DIR))
                norm_rel = rel.replace("\\", "/")
                from scenery_assets import FOLDERS
                if any(norm_rel.startswith('pmx/'+folder+'/') for folder in FOLDERS.values()):continue

                # Extract character name
                parts = norm_rel.split("/")
                while len(parts) > 1 and parts[0].lower() in {'pmx', 'vrm', 'live2d'}:
                    parts = parts[1:]
                folders = parts[:-1]
                char_name = folders[-1].capitalize() if folders else Path(f).stem.capitalize()
                if sum(name.lower().endswith('.pmx') and not name.startswith('._') for name in files) > 1:
                    char_name = Path(f).stem
                problem = None
                try:
                    with open(os.path.join(root, f), 'rb') as model_file:
                        header = model_file.read(9)
                    expected = b'PMX ' if f.lower().endswith('.pmx') else b'glTF'
                    if len(header) < 9 or header[:4] != expected:
                        problem = 'Invalid or incomplete model file. Re-export or replace this file.'
                except OSError:
                    problem = 'Model file is unreadable. Check its permissions or finish copying it.'

                pmx_files.append({
                    "path": norm_rel,
                    "name": char_name,
                    "filename": f,
                    "folders": folders,
                    "error": problem,
                })

    # Cap to max 10 models
    live2d_files = [
        {'path': path.relative_to(MODELS_DIR).as_posix(), 'name': path.parent.name,
         'filename': path.name, 'renderable': True}
        for path in sorted((MODELS_DIR / 'live2d').rglob('*.model3.json'))
    ]
    return {"models": pmx_files, "live2d_models": live2d_files}


@app.post("/api/models/live2d-motion")
async def save_live2d_motion(payload: dict):
    """Save a recorded Live2D motion next to its model as a .motion3.json file."""
    import urllib.parse
    import json
    from atomic_state import atomic_text
    model = str(payload.get("model") or "")
    name = str(payload.get("name") or "").strip()
    motion = payload.get("motion")
    if not model or not name or not isinstance(motion, dict):
        return JSONResponse({"error": "model, name and motion are required."}, status_code=400)
    if not re.fullmatch(r"[A-Za-z0-9 _\-.()]{1,80}", name):
        return JSONResponse({"error": "Use a simple motion name (letters, numbers, spaces, - _ . ( ))."}, status_code=400)
    relative = urllib.parse.unquote(model).replace("\\", "/").strip("/")
    if relative.startswith("models/"):
        relative = relative[len("models/"):]
    candidate = (MODELS_DIR / relative).resolve()
    live2d_root = (MODELS_DIR / "live2d").resolve()
    try:
        candidate.relative_to(live2d_root)
    except ValueError:
        return JSONResponse({"error": "Model path is outside the Live2D library."}, status_code=403)
    if not candidate.is_file() or not candidate.name.casefold().endswith(".model3.json"):
        return JSONResponse({"error": "Choose a Live2D model3.json file."}, status_code=400)
    target = candidate.parent / (name + ".motion3.json")
    if not target.resolve().is_relative_to(candidate.parent):
        return JSONResponse({"error": "Motion path is outside the model folder."}, status_code=403)
    try:
        atomic_text(target,json.dumps(motion, ensure_ascii=False, indent=1))
    except OSError as exc:
        return JSONResponse({"error": "Could not save the motion: " + str(exc)}, status_code=500)
    return {"ok": True, "path": target.relative_to(MODELS_DIR).as_posix()}


@app.get("/api/models/live2d-expressions")
async def list_live2d_expressions(model: str):
    """Read declared and VTube Studio sidecar expressions, animations and settings from a Live2D package."""
    import urllib.parse
    from live2d_expressions import discover_live2d_expressions
    from live2d_vts import discover_live2d_animations, library_scale_reference, port_vtube_settings

    relative = urllib.parse.unquote(model).replace("\\", "/").strip("/")
    candidate = (MODELS_DIR / relative).resolve()
    live2d_root = (MODELS_DIR / "live2d").resolve()
    try:
        candidate.relative_to(live2d_root)
    except ValueError:
        return JSONResponse({"error": "Model path is outside the Live2D library."}, status_code=403)
    if not candidate.is_file() or not candidate.name.casefold().endswith(".model3.json"):
        return JSONResponse({"error": "Choose a Live2D model3.json file."}, status_code=400)
    return {
        "expressions": discover_live2d_expressions(candidate),
        "animations": discover_live2d_animations(candidate),
        "vts": port_vtube_settings(candidate, library_scale_reference(live2d_root)),
    }


@app.post('/api/models/import')
async def import_models(request: Request, files: list[UploadFile] = File(...), model_format: str = Form('auto')):
    from model_import import import_package, MAX_BYTES
    if not _started_locally(request):
        return JSONResponse({'error':'Model packages can only be imported from this computer.'}, 403)
    contents = []
    total = 0
    try:
        if len(files) > 5000:
            raise ValueError('Choose fewer than 5,000 files.')
        for upload in files:
            content = await upload.read(MAX_BYTES - total + 1)
            total += len(content)
            if total > MAX_BYTES:
                raise ValueError('Model packages must be under 512 MB.')
            contents.append((upload.filename or '', content))
        result = await run_in_threadpool(import_package, MODELS_DIR, contents, model_format)
        return {'ok': True, **result}
    except Exception as exc:
        return JSONResponse({'error': f'Import failed: {exc}'}, 400)


@app.get("/api/voices")
async def list_voices():
    """Return all available voice presets (up to 10) plus custom RVC models."""
    rvc_models = scan_rvc_models()
    cfg = get_settings()
    from system_speech import system_voice_presets
    offline = await run_in_threadpool(system_voice_presets)
    return {
        "presets": [*VOICE_PRESETS, *offline],
        "rvc_models": rvc_models,
        "current": {
            "selected_voice": cfg.get("selected_voice", "kokoro_af_heart"),
            "avatar_voice_mode": cfg["avatar_voice_mode"],
            "tts_pitch": cfg.get("tts_pitch", "+0Hz"),
            "tts_rate": cfg.get("tts_rate", "+0%"),
            "rvc_model": cfg.get("rvc_model", ""),
            "rvc_index": cfg.get("rvc_index", ""),
            "rvc_pitch": cfg.get("rvc_pitch", 0),
            "rvc_index_rate": cfg.get("rvc_index_rate", 0.75),
        }
    }


VOICE_FOLDER_NAME = re.compile(r'^[a-z0-9_]{1,48}$')
MAX_RVC_BYTES = 512 * 1024 * 1024


def _rvc_target(folder, filename, suffix):
    """Only one plain, correctly-typed file name may land in this character's own folder."""
    given = Path(str(filename or '')).name
    if not given or given != Path(given).name or Path(given).is_absolute():
        raise ValueError(f'Upload one {suffix} file, not a folder or a renamed archive.')
    target = (folder / given).resolve()
    if target.parent != folder.resolve() or target.suffix.lower() != suffix:
        raise ValueError(f'That {suffix} file name is not allowed.')
    return target


async def _drain_upload(upload, target, limit):
    written = 0
    try:
        with target.open('wb') as handle:
            while chunk := await upload.read(1024 * 1024):
                written += len(chunk)
                if written > limit:
                    raise ValueError('Voice files must be under 512 MB.')
                handle.write(chunk)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


@app.post("/api/voices/upload")
async def upload_voice_model(
    request: Request,
    character_name: str = Form(...),
    pth_file: UploadFile = File(...),
    index_file: UploadFile = File(None),
):
    """Upload custom RVC .pth and .index character voice files."""
    if not _started_locally(request):
        return JSONResponse({'error': 'Voice models can only be uploaded from this computer.'}, 403)
    name_clean = character_name.strip().lower().replace(" ", "_")
    if not VOICE_FOLDER_NAME.match(name_clean):
        return JSONResponse({'error': 'Use up to 48 letters, numbers, underscores or spaces for the character name.'}, 400)
    target_dir = VOICES_DIR / name_clean
    pth_path = index_path = None
    try:
        pth_path = _rvc_target(target_dir, pth_file.filename, '.pth')
        if index_file and index_file.filename:
            index_path = _rvc_target(target_dir, index_file.filename, '.index')
        target_dir.mkdir(parents=True, exist_ok=True)
        # Save the index first: a failed .pth then leaves the previous voice pair untouched.
        if index_path:
            await _drain_upload(index_file, index_path, MAX_RVC_BYTES)
        await _drain_upload(pth_file, pth_path, MAX_RVC_BYTES)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, 400)
    except OSError as error:
        return JSONResponse({'error': f'Could not write the voice files: {error}'}, 400)

    rel_pth = str(pth_path.relative_to(BASE_DIR)).replace("\\", "/")
    rel_index = str(index_path.relative_to(BASE_DIR)).replace("\\", "/") if index_path else None

    # Auto-activate this voice model
    updated = save_settings({
        "selected_voice": f"rvc_{name_clean}",
        "rvc_model": rel_pth,
        "rvc_index": rel_index or "",
    })
    if tts:
        tts.set_voice_preset(f'rvc_{name_clean}')
        tts.avatar_voice_mode = updated['avatar_voice_mode']
        tts.set_rvc_model(str(pth_path), str(index_path) if index_path else None)
    if llm:
        llm.reply_language = 'English'

    return {
        "ok": True,
        "character": character_name,
        "pth": rel_pth,
        "index": rel_index,
    }


@app.post("/api/tts/test")
async def test_tts_voice(payload: dict):
    """Play a sample speech preview with the selected voice and pitch settings."""
    if not tts:
        return JSONResponse({"error": "TTS unavailable"}, 503)

    sample_text = payload.get("text", "Konnichiwa! I am your companion assistant. How do I sound?")
    preset_id = payload.get("voice", "kokoro_af_heart")
    pitch = payload.get("pitch", "+0Hz")
    rate = payload.get("rate", "+0%")
    rvc_model = payload.get("rvc_model")
    rvc_index = payload.get("rvc_index")
    rvc_pitch = payload.get("rvc_pitch", 0)
    rvc_index_rate = payload.get("rvc_index_rate", 0.75)

    # Preview an isolated copy; never restore stale settings over a new choice.
    import copy
    preview = copy.copy(tts)
    preview.avatar_voice_mode = "preset"
    try:
        preview.set_voice_preset(preset_id, pitch, rate)
        preview.set_rvc_model(str(BASE_DIR / rvc_model) if rvc_model else None,
            str(BASE_DIR / rvc_index) if rvc_index else None,
            pitch=rvc_pitch, index_rate=rvc_index_rate)
        audio_file = await preview.speak_to_file_async(sample_text)
        return {"ok": True, "audio": f"/audio/{os.path.basename(audio_file)}", "voice_notice": speech_notice(audio_file)}
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, 500)


@app.get("/api/settings")
async def get_app_settings(request: Request):
    if not _started_locally(request):
        return JSONResponse({'error': 'Settings can only be read from this computer.'}, 403)
    return public_settings(get_settings())


@app.post("/api/settings")
async def update_app_settings(request: Request, payload: dict):
    import re
    long_term_report=None
    relationship_report=None
    if not _started_locally(request):
        return JSONResponse({'error': 'Settings can only be changed from this computer.'}, 403)
    if set(payload)&{'llm_provider','ollama_model','ollama_models_folder','ollama_context','local_timeout','gemini_model','cloud_model','cloud_endpoint'}:
        setup=getattr(app.state,'local_setup',None)
        if setup is not None and not setup.done():await asyncio.shield(setup)
    if 'response_restriction_level' in payload and payload['response_restriction_level'] not in ('off','medium','strict'):
        return JSONResponse({'error':'Choose off, medium or strict response restrictions.'},400)
    if 'evidence_confidence_threshold' in payload:
        import math
        value=payload['evidence_confidence_threshold']
        if type(value) not in (int,float) or not math.isfinite(value) or not 0 <= value <= 1:
            return JSONResponse({'error':'Evidence threshold must be a finite number from 0 to 1.'},400)
    if 'news_area' in payload:
        if not isinstance(payload['news_area'], str) or len(payload['news_area']) > 100:
            return JSONResponse({'error':'News area must be a city or state of up to 100 characters.'},400)
        payload['news_area'] = payload['news_area'].strip()
    if 'conversation_mode' in payload and payload['conversation_mode'] not in ('friend','teacher'):
        return JSONResponse({'error':'Choose Friend or Teacher conversation mode.'},400)
    if 'delivery_spice' in payload:
        return JSONResponse({'error':'Delivery intensity was removed. Friend mode has one voice now.'},400)
    if 'avatar_emotion' in payload and payload['avatar_emotion'] not in ('auto','off','happy','concerned','amused','surprised','focused'):
        return JSONResponse({'error':'Choose a valid reply emotion.'},400)
    if 'computer_access_level' in payload and payload['computer_access_level'] not in ('restricted','full'):
        return JSONResponse({'error':'Choose Restricted or Full computer access.'},400)
    if 'game_play_mode' in payload and payload['game_play_mode'] not in ('singleplayer','multiplayer'):
        return JSONResponse({'error':'Choose Single-player or Multiplayer game mode.'},400)
    if 'user_address' in payload and payload['user_address'] not in ('sir','maam','none'):
        return JSONResponse({'error':'Choose Sir, Ma’am or No title.'},400)
    if 'avatar_presentation' in payload and payload['avatar_presentation'] not in ('auto','feminine','masculine','neutral'):
        return JSONResponse({'error':'Choose a valid avatar presentation.'},400)
    if 'ui_theme' in payload and payload['ui_theme'] not in ('light','dark','system'):
        return JSONResponse({'error':'Choose light, dark or system appearance.'},400)
    for field, limit in (('assistant_name', 80), ('vtuber_name',80), ('wake_word', 120)):
        if field in payload:
            if not isinstance(payload[field], str) or not payload[field].strip() or len(payload[field]) > limit:
                return JSONResponse({'error': f'Enter a valid {field.replace("_", " ")}.'}, 400)
            payload[field] = payload[field].strip()
    if 'transparency_hotkey' in payload:
        from companion_hotkey import parse_hotkey
        try: payload['transparency_hotkey'] = parse_hotkey(payload['transparency_hotkey'])[0]
        except ValueError as error: return JSONResponse({'error':str(error)},400)
    for field in ('phone_system_access_enabled','phone_clipboard_enabled','wake_word_enabled', 'computer_control_enabled', 'preserve_configuration_on_reinstall', 'physics_enabled', 'pmx_texture_reference', 'long_term_memory', 'relationship_adaptation'):
        if field in payload and type(payload[field]) is not bool:
            return JSONResponse({'error': f'{field} must be on or off.'}, 400)
    if 'chat_retention_days' in payload:
        if type(payload['chat_retention_days']) is not int or payload['chat_retention_days'] < 0:
            return JSONResponse({'error': 'chat_retention_days must be a non-negative integer.'}, 400)
    if 'avatar_voice_mode' in payload and payload['avatar_voice_mode'] not in ('automatic', 'preset'):
        return JSONResponse({'error': 'Choose automatic avatar matching or a selected voice.'}, 400)
    if 'selected_voice' in payload and (not isinstance(payload['selected_voice'],str) or not payload['selected_voice'] or len(payload['selected_voice'])>200):
        return JSONResponse({'error':'Choose a valid voice.'},400)
    if 'selected_voice' in payload:payload['selected_voice']=canonical_voice_id(payload['selected_voice'])
    if 'selected_voice' in payload and not str(payload['selected_voice']).startswith('rvc_'):
        payload['rvc_model'] = ''
        payload['rvc_index'] = '' 
    if str(payload.get('selected_voice','')).startswith('system_'):
        from system_speech import system_voice_presets
        available=await run_in_threadpool(system_voice_presets)
        if not any(p['id']==payload['selected_voice'] for p in available):
            return JSONResponse({'error':'That Offline voice is no longer installed. Choose another Windows voice.'},400)
    from cloud_api import detect_provider, PROVIDERS, validate as validate_cloud
    from credentials import get_cloud_key, set_cloud_key
    cloud_key=payload.pop('api_key',None)
    if cloud_key is not None and (not isinstance(cloud_key,str) or len(cloud_key)>1024 or any(ord(c)<32 or ord(c)>126 for c in cloud_key)):
        return JSONResponse({'error':'Invalid API key.'},400)
    provider=payload.get('llm_provider',get_settings()['llm_provider'])
    if provider=='auto':
        try:provider=detect_provider((cloud_key or '').strip()) if cloud_key else get_settings()['llm_provider']
        except ValueError as error:return JSONResponse({'error':str(error)},400)
        payload['llm_provider']=provider
    if provider not in ('ollama','gemini',*PROVIDERS):return JSONResponse({'error':'Choose a supported provider or custom OpenAI-compatible endpoint.'},400)
    if cloud_key and cloud_key.strip() and provider=='gemini':payload['gemini_api_key']=cloud_key.strip()
    if provider=='gemini' and payload.get('cloud_model'):payload['gemini_model']=payload['cloud_model']
    if provider in PROVIDERS:
        previous=get_settings()
        try:
            base,cloud_model,cloud_vision=validate_cloud(provider,payload.get('cloud_model','') if provider!=previous['llm_provider'] else payload.get('cloud_model',previous.get('cloud_model','')),payload.get('cloud_endpoint',previous.get('cloud_endpoint','')),payload.get('cloud_vision') if 'cloud_vision' in payload else (previous.get('cloud_vision',False) if provider==previous['llm_provider'] else None))
        except ValueError as error:return JSONResponse({'error':str(error)},400)
        payload.update(cloud_model=cloud_model,cloud_endpoint=base,cloud_vision=cloud_vision)
        if not (cloud_key and cloud_key.strip()) and not get_cloud_key(provider,base) and not payload.get('clear_cloud_key'):
            return JSONResponse({'error':f'Enter a key for {provider}; keys from other providers will not be reused.'},400)
        payload['gemini_fallback_enabled']=False
    if 'gemini_model' in payload and (not isinstance(payload['gemini_model'], str) or
            not re.fullmatch(r'[A-Za-z0-9._-]{1,100}', payload['gemini_model'])):
        return JSONResponse({'error': 'Enter a valid Gemini model name.'}, 400)
    key = payload.get('gemini_api_key')
    if key is not None and (not isinstance(key, str) or len(key) > 512 or any(ord(c) < 32 or ord(c) > 126 for c in key)):
        return JSONResponse({'error': 'Invalid Gemini API key.'}, 400)
    from ollama_runtime import validate_folder
    if 'ollama_model' in payload and (not isinstance(payload['ollama_model'], str) or
            not re.fullmatch(r'[A-Za-z0-9._:/-]{1,150}', payload['ollama_model'])):
        return JSONResponse({'error': 'Enter a valid local model name.'}, 400)
    if 'game_ollama_model' in payload and (not isinstance(payload['game_ollama_model'],str) or
            (payload['game_ollama_model'] and not re.fullmatch(r'[A-Za-z0-9._:/-]{1,150}',payload['game_ollama_model']))):
        return JSONResponse({'error':'Choose a valid game model name.'},400)
    if 'game_cloud_auto_enabled' in payload and type(payload['game_cloud_auto_enabled']) is not bool:
        return JSONResponse({'error':'Choose whether automatic game cloud fallback is enabled.'},400)
    if 'game_vram_auto_close_enabled' in payload and type(payload['game_vram_auto_close_enabled']) is not bool:
        return JSONResponse({'error':'Choose whether the game VRAM auto-close safeguard is enabled.'},400)
    for field, minimum, maximum in (('ollama_context', 1024, 8192), ('local_timeout', 5, 120)):
        if field in payload and (type(payload[field]) is not int or not minimum <= payload[field] <= maximum):
            return JSONResponse({'error': f'{field} must be between {minimum} and {maximum}.'}, 400)
    if 'gemini_fallback_enabled' in payload and type(payload['gemini_fallback_enabled']) is not bool:
        return JSONResponse({'error': 'Choose whether cloud fallback is enabled.'}, 400)
    if 'web_search_enabled' in payload and type(payload['web_search_enabled']) is not bool:
        return JSONResponse({'error': 'Choose whether Sakura may look answers up online.'}, 400)
    brave_key = payload.pop('brave_key', None)
    if brave_key is not None and (not isinstance(brave_key, str) or len(brave_key) > 200
            or any(ord(c) < 32 or ord(c) > 126 for c in brave_key)):
        return JSONResponse({'error': 'Invalid Brave Search API key.'}, 400)
    try:
        if 'ollama_models_folder' in payload:
            payload['ollama_models_folder'] = validate_folder(payload['ollama_models_folder'])
        combined = {**get_settings(), **payload}
        if combined['gemini_fallback_enabled']:
            from credentials import saved_cloud_keys
            saved = await run_in_threadpool(saved_cloud_keys, key or '')
            if payload.get('clear_gemini_key'):
                saved = [item for item in saved if item[0] != 'gemini']
            incoming = bool(cloud_key and cloud_key.strip()) and provider in PROVIDERS and not payload.get('clear_cloud_key')
            if not saved and not incoming:
                return JSONResponse({'error': 'Save an API key for any cloud provider to enable automatic fallback.'}, 400)
        # The Companion chooser saves settings before Unity sends its mode
        # change. set_tracking_mode(False) configures the saved model once the
        # tracking-only guard has been released. Never lift that guard here.
        resume_local = (EDITION != 'vtuber' and getattr(app.state, 'tracking_only', False)
                        and payload.get('vtuber_tracking_only') is False
                        and payload.get('llm_provider') == 'ollama')
        if llm and provider=='ollama' and not resume_local and any(field in payload for field in ('llm_provider', 'ollama_model', 'ollama_models_folder', 'ollama_context', 'gemini_fallback_enabled', 'local_timeout')):
            if combined['ollama_model'] != getattr(llm, 'model', ''):
                # Naming it first is the point: this call can block while Ollama starts and the
                # previous model releases the card, so the user would otherwise just see a freeze.
                from model_selection import label_of
                llm.announce_switch(f'Switching to {label_of(combined["ollama_model"])}.')
            try:
                await run_in_threadpool(llm.configure_local, combined['ollama_model'], combined['ollama_models_folder'] if combined['llm_provider'] == 'ollama' else '',
                    combined['gemini_fallback_enabled'], combined['ollama_context'], combined['local_timeout'],
                    validate=combined['llm_provider'] == 'ollama')
            except (ValueError, OSError):
                llm.announce_switch('')
                raise
    except (ValueError, OSError) as exc:
        return JSONResponse({'error': str(exc)}, 400)
    try:
        if payload.get("selected_voice", "").startswith("rvc_"):
            model_rel = payload.get("rvc_model", "")
            model_path = (BASE_DIR / model_rel) if model_rel else None
            if not model_path or not model_path.is_file():
                return JSONResponse({"error": "The selected voice model file was not found. Re-scan voices or upload the .pth model again."}, 400)
        if provider in PROVIDERS:
            if payload.get('clear_cloud_key'):set_cloud_key(provider,'',payload.get('cloud_endpoint',''))
            elif cloud_key and cloud_key.strip():set_cloud_key(provider,cloud_key.strip(),payload.get('cloud_endpoint',''))
        if payload.get('clear_brave_key'):
            set_cloud_key('brave','')
        elif brave_key and brave_key.strip():
            set_cloud_key('brave',brave_key.strip())
        if payload.get('clear_gemini_key'):
            set_gemini_key('')
        elif key and key.strip():
            set_gemini_key(key.strip())
        updated = save_settings(payload)
        if llm and 'web_search_enabled' in payload:
            llm.web_search_enabled = payload['web_search_enabled']
        if llm and (cloud_key is not None or any(field in payload for field in ('llm_provider','gemini_model','gemini_api_key','clear_gemini_key','cloud_model','cloud_endpoint','cloud_vision','clear_cloud_key'))):
            await run_in_threadpool(configure_saved_ai,llm,updated)
    except OSError:
        return JSONResponse({'error': 'Windows could not save or read your Gemini key.'}, 500)
    if llm and "assistant_name" in payload:
        await run_in_threadpool(llm.set_assistant_name, payload["assistant_name"])
    if llm and 'vtuber_name' in payload:
        await run_in_threadpool(llm.set_vtuber_name,payload['vtuber_name'])
    if llm and 'avatar_presentation' in payload:
        llm.avatar_presentation=payload['avatar_presentation']
    if llm and 'user_address' in payload:
        llm.user_address=payload['user_address']
    if llm and 'conversation_mode' in payload:
        llm.conversation_mode=payload['conversation_mode']
    if llm and 'long_term_memory' in payload:
        # Switching it off releases the store but leaves the file alone: a mis-click must not
        # destroy months of facts. Clear memory is the action that erases them.
        long_term_report=await run_in_threadpool(llm.configure_long_term_memory,payload['long_term_memory'])
    if llm and 'relationship_adaptation' in payload:
        # Off makes the derived numbers silent rather than deleting them: the switch decides whether
        # pacing state reaches the prompt, and the file stays on this PC for the user to clear.
        relationship_report=await run_in_threadpool(llm.configure_relationship,payload['relationship_adaptation'])
    if llm and 'evidence_confidence_threshold' in payload:
        llm.evidence_confidence_threshold=payload['evidence_confidence_threshold']
    if llm and 'response_restriction_level' in payload:
        llm.response_restriction_level=payload['response_restriction_level']
    if llm and 'selected_voice' in payload:
        from config import voice_language
        llm.reply_language = voice_language(payload['selected_voice'])
    if tts:
        if "avatar_voice_mode" in updated:
            tts.avatar_voice_mode = updated["avatar_voice_mode"]
        if "selected_voice" in payload:
            tts.set_voice_preset(
                payload["selected_voice"],
                payload.get("tts_pitch"),
                payload.get("tts_rate"),
            )
        if "rvc_model" in payload:
            m_path = str(BASE_DIR / payload["rvc_model"]) if payload.get("rvc_model") else None
            i_path = str(BASE_DIR / payload["rvc_index"]) if payload.get("rvc_index") else None
            tts.set_rvc_model(
                m_path,
                i_path,
                pitch=payload.get("rvc_pitch", 0),
                index_rate=payload.get("rvc_index_rate", 0.75),
            )
    if tts and any(field in payload for field in ('selected_voice', 'rvc_model')):
        try:
            await sync_selected_rvc_service()
        except RuntimeError as exc:
            return JSONResponse({'error': f'Voice selected, but RVC could not start: {exc}'}, 503)
    return {"ok": True, "settings": public_settings(updated), "voice_notice": None,
            **({'long_term_memory': long_term_report} if long_term_report is not None else {}),
            **({'relationship_adaptation': relationship_report} if relationship_report is not None else {})}


@app.post('/api/ollama/models')
async def local_models(payload: dict):
    from ollama_runtime import list_models, ensure_default_server
    folder=payload.get('folder', '')
    # The bundled Ollama is started lazily by the AI service, but the startup
    # chooser asks for installed models before any AI call. Start the default
    # server here so a machine with downloaded models is not told to download
    # them again just because the service has not booted yet.
    if not folder:
        await run_in_threadpool(ensure_default_server)
    try:
        models = await run_in_threadpool(list_models, folder)
        return {'models': models}
    except (ValueError, OSError) as exc:
        return JSONResponse({'error': str(exc)}, 400)

@app.get('/api/ollama/manager')
async def model_manager_status():
    from local_model_manager import manager
    return {'catalog':manager.catalog(),'job':manager.status()}

@app.post('/api/ollama/manager/{operation}')
async def manage_local_model(request: Request, operation: str, payload: dict):
    from local_model_manager import manager
    if not _started_locally(request):
        return JSONResponse({'error':'Model downloads and uninstalls can only be started from this computer.'},403)
    if EDITION=='vtuber' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Manage language models in Companion AI mode.'},409)
    try:
        cfg=get_settings()
        folder=payload.get('folder',cfg.get('ollama_models_folder',''))
        model=str(payload.get('model','')).strip()
        if operation=='search':
            from local_model_manager import registry_search
            return await run_in_threadpool(registry_search,payload.get('query',''),payload.get('family',''))
        if operation=='details':
            from local_model_manager import model_details
            return await run_in_threadpool(model_details,model,folder)
        if operation=='import':
            from local_model_manager import import_gguf
            return await run_in_threadpool(import_gguf,manager,model,payload.get('paths'),folder)
        if operation=='download':return await run_in_threadpool(manager.download,model,folder)
        if operation=='delete':
            if payload.get('confirm')!=model:raise ValueError('Confirm the exact model to uninstall.')
            protected=[cfg.get('game_ollama_model'),cfg.get('ollama_model'),getattr(llm,'model',''),getattr(llm,'vision_model',cfg.get('ollama_vision_model',''))]
            return await run_in_threadpool(manager.remove,model,folder,protected)
        raise ValueError('Unknown model operation.')
    except Exception as error:
        return JSONResponse({'error':str(error)},400)

@app.post('/api/llm/models')
async def discover_cloud_models(payload:dict):
    if EDITION=='vtuber' or getattr(app.state,'tracking_only',False):return JSONResponse({'error':'Cloud model discovery is available in AI modes only.'},409)
    from cloud_api import detect_provider,PROVIDERS
    from cloud_diagnostics import discover
    from credentials import get_cloud_key,get_gemini_key
    try:
        settings=get_settings();provider=str(payload.get('provider') or settings['llm_provider']);key=str(payload.get('api_key') or '').strip()
        if provider=='auto':provider=detect_provider(key) if key else settings['llm_provider']
        if provider!='gemini' and provider not in PROVIDERS:raise ValueError('Choose a cloud provider first.')
        endpoint=str(payload.get('endpoint') or '')
        if not key:key=get_gemini_key() if provider=='gemini' else get_cloud_key(provider,endpoint)
        models=await run_in_threadpool(discover,provider,key,str(payload.get('model') or ''),endpoint)
        return {'ok':True,'provider':provider,'models':models,'message':'Model listing does not verify generation quota or image support. Select a model and use Test API.'}
    except ValueError as error:return JSONResponse({'error':str(error)},400)

@app.post("/api/llm/test")
async def test_llm_connection():
    if not llm:
        return JSONResponse({'error': 'The assistant is still starting.'}, 503)
    from starlette.concurrency import run_in_threadpool
    try:
        if llm.provider == 'gemini':
            message = await run_in_threadpool(llm.test_gemini_connection)
        elif llm.provider!='ollama':
            message = await run_in_threadpool(llm.test_cloud_connection)
        else:
            local_ready = await run_in_threadpool(llm.is_available)
            if llm.fallback_enabled:
                provider = await run_in_threadpool(llm.test_fallback_connection)
                message = (f'Local Ollama and {provider} fallback are ready.' if local_ready
                           else f'Local Ollama is unavailable; {provider} fallback is ready.')
            elif not local_ready:
                return JSONResponse({'error': 'Ollama or the selected local model is unavailable.'}, 503)
            else:
                message = 'Connected to local Ollama.'
        return {'ok': True, 'message': message}
    except ValueError as exc:
        message = str(exc)
        if llm.gemini_api_key:
            message = message.replace(llm.gemini_api_key, '[redacted]')
        return JSONResponse({'error': message}, 400)
    except Exception:
        return JSONResponse({'error': 'Connection failed. Check your network and try again.'}, 400)


def get_vision_status():
    status = _vision_status()
    try:
        import ocr
        status['ocr'] = bool(ocr.engine_name())
    except Exception:
        status['ocr'] = False
    return status


def _vision_status():
    if llm is None:
        return {'ready': False, 'model': '', 'message': 'Start Companion AI to use vision.'}
    if llm and llm.provider not in ('ollama','gemini'):
        return {'ready':bool(llm.cloud_api_key) and llm.cloud_vision,'model':llm.cloud_model,
                'message':'Cloud image support follows your selected model. Enable images only for vision-capable models in Settings > AI.'}
    if llm and llm.provider == 'gemini':
        return {'ready': bool(llm.gemini_api_key), 'model': llm.gemini_model,
                'message': 'Gemini screen vision is configured.' if llm.gemini_api_key else 'Add your Gemini key in Settings > AI.'}
    import requests
    try:
        response = requests.post(f"{llm.base_url}/api/show", json={"model": llm.vision_model}, timeout=5)
        if response.status_code == 200 and "vision" in response.json().get("capabilities", []):
            return {"ready": True, "model": llm.vision_model, "message": "Screen vision is ready."}
        return {"ready": False, "model": OLLAMA_VISION_MODEL,
                "message": "The local screen vision model is not ready yet. Finish downloading " + OLLAMA_VISION_MODEL + " in Ollama, then try again."}
    except requests.RequestException:
        return {"ready": False, "model": OLLAMA_VISION_MODEL,
                "message": "Ollama is offline. Start Ollama to enable screen vision."}


@app.get("/api/screen/status")
async def screen_status():
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(get_vision_status)


def resolve_translation_engine():
    from local_model_manager import translation_engine
    return translation_engine(llm, _vision_status(), get_settings())


TRANSLATION_SETUP = 'Manga translation needs a vision model. Open AI settings and select an installed Qwen3-VL model or a cloud model that supports images.'


@app.post('/api/reader/windows')
async def reader_windows(payload: dict):
    """Every window the reader could point at, so the picker looks like a share screen."""
    from starlette.concurrency import run_in_threadpool
    import os as _os
    import screen_reader
    return await run_in_threadpool(screen_reader.list_windows, _os.getpid())


@app.post('/api/reader/target')
async def reader_target(payload: dict):
    """Point the reader at one window. Nothing here is remembered or written down."""
    from starlette.concurrency import run_in_threadpool
    import screen_translation
    return await run_in_threadpool(screen_translation.session.target, payload.get('handle'), payload.get('own'))


@app.post('/api/reader/translate')
async def reader_translate(payload: dict):
    from starlette.concurrency import run_in_threadpool
    import screen_translation
    if llm is not None:
        screen_translation.session.translate_lines = llm.translate_lines
        screen_translation.session.read_comic = None
    try:
        return await run_in_threadpool(screen_translation.session.translate, payload.get('language', ''))
    except Exception as exc:
        print('reader translate failed:', repr(exc), flush=True)
        reason = str(exc).strip()[:200] or exc.__class__.__name__
        return JSONResponse({'error': f'Translation failed: {reason}'}, 502)


@app.post('/api/reader/live/start')
async def reader_live_start(payload: dict):
    """Watch one window frame by frame and draw English over it. Nothing is written down."""
    from starlette.concurrency import run_in_threadpool
    import live_reader
    if EDITION == 'vtuber' or getattr(app.state, 'tracking_only', False):
        return JSONResponse({'error': 'Manga translation is available in Companion mode.'}, 409)
    vision = await run_in_threadpool(resolve_translation_engine)
    if vision is None:
        return JSONResponse({'error': TRANSLATION_SETUP}, 503)
    live_reader.live.translate_lines = vision.translate_lines
    live_reader.live.read_comic = vision.translate_bubble
    try:
        return await run_in_threadpool(live_reader.live.start, payload.get('handle'), payload.get('language', ''))
    except Exception as exc:
        print('reader live start failed:', repr(exc), flush=True)
        return JSONResponse({'error': f'Live translation could not start: {str(exc)[:160]}'}, 502)


@app.post('/api/reader/live/frame')
async def reader_live_frame(payload: dict):
    """One frame from the phone: read it here and hand back English boxes. Nothing is stored."""
    from starlette.concurrency import run_in_threadpool
    import base64
    import binascii
    import live_reader
    if llm is not None:
        live_reader.live.translate_lines = llm.translate_lines
    encoded = payload.get('image') or ''
    if not isinstance(encoded, str) or len(encoded) > 5_600_000:
        return JSONResponse({'error': 'That frame is too large.'}, 413)
    try:
        data = base64.b64decode(encoded, validate=False)
    except (ValueError, binascii.Error):
        return JSONResponse({'error': 'That frame was not readable.'}, 400)
    if not data:
        return JSONResponse({'error': 'That frame was empty.'}, 400)
    try:
        return await run_in_threadpool(live_reader.read_frame, data, payload.get('language', ''))
    except Exception as exc:
        print('reader frame failed:', repr(exc), flush=True)
        return JSONResponse({'error': f'Frame translation failed: {str(exc)[:160]}'}, 502)


@app.post('/api/reader/live/status')
async def reader_live_status():
    import live_reader
    return live_reader.live.status()


@app.post('/api/reader/live/stop')
async def reader_live_stop():
    from starlette.concurrency import run_in_threadpool
    import live_reader
    return await run_in_threadpool(live_reader.live.stop)


@app.post('/api/reader/stop')
async def reader_stop():
    from starlette.concurrency import run_in_threadpool
    import screen_translation
    return await run_in_threadpool(screen_translation.session.stop)

@app.post('/api/vtuber/connect')
async def connect_vtuber(payload: dict):
    from live_chat import chat
    link = payload.get('link')
    if not isinstance(link, str) or len(link) > 2048:
        return JSONResponse({'error': 'Enter a YouTube livestream link.'}, 400)
    try:
        identity = await run_in_threadpool(chat.connect, link, payload.get('twitch_username',''), payload.get('twitch_token',''),payload.get('service'),payload.get('twitch_link',''))
        app.state.ai_vtuber_audio = True
        from screen_audio import listener
        await run_in_threadpool(listener.set_computer_only, True)
        return {'ok': True, 'video_id': identity}
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, 400)


@app.post('/api/vtuber/disconnect')
async def disconnect_vtuber():
    app.state.ai_vtuber_audio = False
    from screen_audio import listener
    await run_in_threadpool(listener.set_computer_only, False)
    from live_chat import chat
    await run_in_threadpool(chat.stop)
    return {'ok': True}


@app.get('/api/vtuber/messages')
async def vtuber_messages():
    from live_chat import chat
    return chat.poll()


@app.post('/api/points/configure')
async def configure_points(payload: dict):
    from twitch_points import points
    if type(payload.get('enabled')) is not bool:
        return JSONResponse({'error': 'enabled must be true or false'}, 400)
    try:
        if payload['enabled']:
            await run_in_threadpool(points.start)
        else:
            await run_in_threadpool(points.stop)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, 400)
    return {'ok': True}


@app.get('/api/points/status')
async def points_status():
    from twitch_points import points
    return await run_in_threadpool(points.poll)


from twitch_auth import router as twitch_auth_router
app.include_router(twitch_auth_router)
from cubism_editor import register_cubism_routes
register_cubism_routes(app)


@app.get('/api/plugins/custom-parameters')
async def custom_plugin_parameters():
    from vts_custom_parameters import public
    return {'parameters': await run_in_threadpool(public)}


def validate_screen_frames(frames, screen_image):
    import base64, binascii
    if frames is None: return []
    if not isinstance(frames, list) or len(frames) > 3 or (frames and not screen_image):
        raise ValueError('Live screen frames require an active screen image and at most three frames.')
    if sum(len(frame) if isinstance(frame, str) else 8_000_001 for frame in frames) > 8_000_000:
        raise ValueError('Live screen frames are too large.')
    for frame in frames:
        try:
            if not isinstance(frame, str) or len(frame) > 4_000_000 or not base64.b64decode(frame, validate=True).startswith(b'\xff\xd8\xff'):
                raise ValueError()
        except (ValueError, binascii.Error):
            raise ValueError('Invalid live screen frame.') from None
    return frames


async def short_singing_reply(text,cfg):
    from singing import make_vocalise,named_song
    if not tts:return JSONResponse({'error':'Select an available voice first.'},503)
    import uuid
    from config import AUDIO_DIR,voice_language
    try:
        source=await tts.speak_to_file_async('La.')
        target=AUDIO_DIR/('sing-'+uuid.uuid4().hex+'.wav')
        await run_in_threadpool(make_vocalise,source,target)
        language=voice_language(cfg.get('selected_voice','kokoro_af_heart'))
        reply={'Hindi':'यह रही एक छोटी सी नई ला-ला धुन।','Hinglish':'Yeh rahi ek chhoti si original la-la dhun.'}.get(language,'Here is a short original la-la tune.')
        if named_song(text):
            reply={'Hindi':'मैं अभी उस गाने को नहीं गा सकती। इसकी जगह एक छोटी सी अपनी धुन सुनाती हूँ।',
                   'Hinglish':'Main abhi woh gaana perform nahi kar sakti. Uski jagah ek chhoti original dhun sunati hoon.'}.get(language,"I can’t perform that named song yet. Here’s a short original tune instead.")
        return {'reply':reply,'audio':None,'performance_audio':'/audio/'+target.name,'voice_error':None}
    except Exception:
        return JSONResponse({'error':'The short tune could not be generated with this voice. Try a local Kokoro voice.'},503)


@app.post('/api/vtuber/reply')
async def reply_vtuber(payload: dict):
    if not llm:
        return JSONResponse({'error': 'Sakura is still starting.'}, 503)
    author, text = payload.get('author', ''), payload.get('text', '')
    if not isinstance(author, str) or not isinstance(text, str) or not text.strip() or len(text) > 500 or len(author) > 80:
        return JSONResponse({'error': 'Invalid viewer message.'}, 400)
    # Explicit avatar actions are deterministic and should run before the
    # factual-response gate. Viewer performance remains isolated from private
    # companion memory and only runs when the renderer reports capability.
    cfg=get_settings()
    from dance_commands import dance_action, dance_reply
    motion=dance_action(text)
    if motion:
        if motion=='unsupported':
            return {'reply':'I can do Groove, Side step, Arm wave, Twist, Disco and March. Which would you like?',
                    'speech_reply':'I can do Groove, Side step, Arm wave, Twist, Disco and March. Which would you like?',
                    'audio':None,'avatar_motion':None,'response_kind':'conversation'}
        from config import voice_language
        supported=payload.get('avatar_can_dance') is True
        reply=dance_reply(motion,voice_language(get_settings().get('selected_voice','kokoro_af_heart')),supported)
        from tts import polish_spoken_text
        return {'reply':reply,'speech_reply':polish_spoken_text(reply),'audio':None,
                'avatar_motion':motion if supported else None,'response_kind':'conversation'}
    from singing import requested as singing_requested
    if singing_requested(text):
        return await short_singing_reply(text,cfg)
    from response_evidence import retrieve, response_answer, threshold
    cfg['_cohost']=True
    try:
        image=payload.get('screen_image')
        validate_screen_frames(payload.get('screen_frames'),image)
        if image:validate_screen_frames([image],image)
    except ValueError as error:
        return JSONResponse({'error':str(error)},400)
    if cfg.get('response_restriction_level')=='off':
        from tts import polish_spoken_text
        llm.response_restriction_level='off'
        reply=await run_in_threadpool(llm.viewer_reply,author,text,screen_image=image,screen_frames=payload.get('screen_frames'))
        return {'reply':reply,'speech_reply':polish_spoken_text(reply),'audio':None,'response_kind':'conversation','response_policy':'Normal'}
    try:raw=await run_in_threadpool(retrieve,text,cfg,(),False)
    except Exception:raw=None
    answer=await run_in_threadpool(response_answer,raw,threshold(cfg),text,cfg,llm)
    return await _strict_reply(answer,{'defer_audio':True})



def _agent_task_identifier(payload):
    """The Agent-mode task a chat message was sent from, or '' for ordinary conversation."""
    value=payload.get('agent_task')
    return value.strip()[:64] if isinstance(value,str) and value.strip() else ''


def _agent_task_brief(payload):
    """What the open Agent-mode task can tell a chat reply, so a question about it is not guessed.

    The thread itself is stored by the Agent API when the panel posts the exchange, keeping this
    route to a read-only view of the task record.
    """
    identifier=_agent_task_identifier(payload)
    if not identifier:return ''
    from agent_runtime import runtime as agent_runtime
    try:return agent_runtime.conversation_context(identifier)
    except (OSError,ValueError):return ''


async def _chat_core(payload: dict, resolved_reply=None, skip_retrieval=False, preflight=False, offer_search=False):
    setup=getattr(app.state,'local_setup',None)
    if setup is not None and not setup.done():await asyncio.shield(setup)
    text = payload.get("text", "").strip()
    if not text:
        return JSONResponse({"error": "empty message"}, 400)

    cfg = get_settings()
    from chat_attachments import attachments as attachment_store
    try:attached=attachment_store.get(payload.get('attachments',[]))
    except ValueError as error:return JSONResponse({'error':str(error)},400)
    if attached:
        skip_retrieval=True
        if any(item['kind']=='image' for item in attached):
            vision=await run_in_threadpool(get_vision_status)
            if not vision['ready']:return JSONResponse({'error':'Image attachments need a vision-capable local model or cloud provider.'},503)
    if llm and cfg.get('selected_voice'):
        from config import voice_language
        llm.reply_language = voice_language(cfg['selected_voice'])

    screen_image = payload.get("screen_image")
    try:
        screen_frames = validate_screen_frames(payload.get("screen_frames"), screen_image)
    except ValueError as error:
        return JSONResponse({"error": str(error)}, 400)
    avatar_image = payload.get("avatar_image")
    if payload.get('screen_observation'):
        if not llm or not screen_image or not screen_frames:
            return JSONResponse({'error':'Screen observation requires captured frames.'},400)
        # Reuse the bounded JPEG validation for all supplied screen frames.
        try:validate_screen_frames([screen_image],screen_image)
        except ValueError as error:return JSONResponse({'error':str(error)},400)
        vision=await run_in_threadpool(get_vision_status)
        if not vision['ready']:return JSONResponse({'error':vision['message']},503)
        from screen_audio import listener
        recorded=await run_in_threadpool(llm.observe_screen,screen_image,screen_frames,listener.context())
        return {'recorded':recorded}
    camera_image = payload.get('camera_image')
    if camera_image is not None:
        import base64, binascii
        try:
            if not isinstance(camera_image,str) or len(camera_image)>1_000_000:
                raise ValueError()
            if not base64.b64decode(camera_image,validate=True).startswith(b'\xff\xd8\xff'):
                raise ValueError()
        except (ValueError,binascii.Error):
            return JSONResponse({'error':'Camera image must be a bounded JPEG.'},400)
        if getattr(app.state,'tracking_only',False) or payload.get('ai_vtuber'):
            return JSONResponse({'error':'Companion camera access is unavailable in VTuber mode.'},409)
        vision = await run_in_threadpool(get_vision_status)
        if not vision['ready']:
            return JSONResponse({'error':'Camera access needs Gemini or an installed Qwen-VL vision model.'},503)
    if preflight:return None
    if not attached and not any(payload.get(key) for key in ('screen_reaction','camera_reaction','ai_vtuber')):
        from model_identity import identity_reply
        identity=identity_reply(text,llm,cfg)
        if identity:return identity
    if not payload.get('screen_reaction') and not payload.get('camera_reaction') and not getattr(app.state,'tracking_only',False):
        from avatar_selection import request as avatar_selection_request
        selection=await run_in_threadpool(avatar_selection_request,text,MODELS_DIR)
        if selection:return {**selection,'audio':None,'response_kind':'avatar_selection'}
        from avatar_room import requested_action
        requested=requested_action(text)
        if requested and requested!='explore' and isinstance(payload.get('avatar_room'),list) and requested in payload['avatar_room']:
            from personal_features import features as room_features
            if not room_features().guest():
                reply={'bed':'I’ll head to bed. Say “wake up Sakura” or your wake phrase when you need me.','home':'Returning to my starting place.','desk':'I’ll walk to the virtual desk.','mirror':'I’ll walk to the virtual mirror.','sit':'I’ll walk to the marked chair and sit.','walk':'I’ll walk to the marked point.','roam':'I’ll walk around along the route you marked. Ask me to come back when you want me here.','nod':'Okay.','shake_head':'Okay.','stretch':'I’ll stretch.'}[requested]
                return {'reply':reply,'audio':None,'response_kind':'avatar_room','avatar_motion':'room:'+requested}
    if payload.get('camera_reaction'):
        if not camera_image:
            return JSONResponse({'error':'Enable Companion camera access first.'},400)
        reply=await run_in_threadpool(llm.camera_reaction,camera_image)
        emotion=None
        if reply and reply.strip().startswith('{'):
            try:
                import json
                observation=json.loads(reply)
                if not isinstance(observation.get('reply'),str):raise ValueError()
                reply=observation['reply'].strip()[:600]
                if observation.get('emotion') in ('surprised','happy','amused','focused','concerned'):
                    emotion=observation['emotion']
            except (ValueError,TypeError,AttributeError):
                reply='[QUIET]'
        return {'reply':reply,'emotion':emotion,'audio':None,'voice_error':None}
    from dance_commands import dance_action, dance_reply, hand_action, hand_reply, dance_style_followup
    from avatar_gestures import laugh_request
    laughter=laugh_request(text) if not payload.get('screen_reaction') else None
    if laughter and not getattr(app.state,'tracking_only',False):
        supported=payload.get('avatar_can_dance') is True
        reply='😄' if supported else 'Select a rigged PMX or VRM model and turn off face tracking so I can perform the laugh.'
        app.state.last_avatar_action=None
        if llm:await run_in_threadpool(llm.remember_exchange,text,'Shared a laugh.' if supported else reply)
        return {'reply':reply,'audio':None,'voice_error':None,'avatar_motion':laughter if supported else None,
                'performance_audio':('/static/audio/reactions/'+('laugh-belly.wav' if laughter=='laugh_bend' else 'laugh-short.wav')+'?v=natural86') if supported else None}
    from singing import requested as singing_requested
    if not payload.get('screen_reaction') and singing_requested(text):
        result=await short_singing_reply(text,cfg)
        if isinstance(result,dict) and llm:await run_in_threadpool(llm.remember_exchange,text,result['reply'])
        return result
    hand=hand_action(text) if not payload.get('screen_reaction') else None
    if hand and not getattr(app.state,'tracking_only',False):
        from config import voice_language
        supported=payload.get('avatar_can_dance') is True
        reply=hand_reply(hand,voice_language(cfg.get('selected_voice','kokoro_af_heart')),supported)
        app.state.last_avatar_action=None
        if llm:await run_in_threadpool(llm.remember_exchange,text,reply)
        return {'reply':reply,'audio':None,'voice_error':None,'avatar_motion':hand if supported else None}
    motion=dance_action(text) if not payload.get('screen_reaction') else None
    if not payload.get('screen_reaction'):
        current=payload.get('avatar_dance_style') or (getattr(app.state,'last_dance_style',None) if getattr(app.state,'last_avatar_action',None)=='dance' else None)
        motion=dance_style_followup(text,current) or motion
    if not motion and getattr(app.state,'last_avatar_action',None)=='dance' and not payload.get('screen_reaction'):
        import re
        if re.search(r'\b(?:just do|show me|want to see|do what (?:you|u) have)\b',text,re.I):motion='groove'
    if motion and not getattr(app.state,'tracking_only',False):
        from config import voice_language
        supported=payload.get('avatar_can_dance') is True
        from user_address import address_text
        if motion=='unsupported':
            return {'reply':'I have Groove, Side step, Arm wave, Twist, Disco and March. Which would you like?','audio':None,'avatar_motion':None}
        reply=address_text(dance_reply(motion,voice_language(cfg.get('selected_voice','kokoro_af_heart')),supported),'none' if payload.get('ai_vtuber') else cfg.get('user_address','sir'))
        app.state.last_avatar_action='dance' if supported and motion!='stop' else None
        app.state.last_dance_style=motion if supported and motion!='stop' else None
        if llm:await run_in_threadpool(llm.remember_exchange,text,reply)
        return {'reply':reply,'audio':None,'voice_error':None,'avatar_motion':motion if supported else None}
    if not payload.get('screen_reaction'):app.state.last_avatar_action=None
    from assistant_commands import run_command
    command_reply = resolved_reply
    if command_reply is None and not skip_retrieval and not payload.get('screen_reaction') and local_pc_command_allowed(cfg,payload):
        from command_approval import required,propose
        if required(text,cfg):
            try:
                identifier=propose(text,'phone' if payload.get('phone') else ('ai-vtuber' if payload.get('ai_vtuber') else 'desktop'))
            except ValueError as error:
                # The action refers to something that no longer exists (a dead PID, a
                # missing file). Offer nothing to approve and run nothing.
                return {'reply':str(error),'audio':None,'response_kind':'clarification'}
            return {'reply':'Review this PC action before it runs: '+text,'audio':None,'command_approval':identifier}
    workflow = None
    if command_reply is None and not skip_retrieval and not payload.get('screen_reaction') and not payload.get('phone'):
        # An explicit multi-step sequence runs on a worker thread: acknowledge now,
        # report each step as it lands, instead of staying silent until the last one.
        from assistant_commands import background_sequence
        pending = await run_in_threadpool(background_sequence, text, local_pc_command_allowed(cfg, payload), cfg.get('assistant_name', 'Sakura'), 'phone' if payload.get('phone') else ('ai-vtuber' if payload.get('ai_vtuber') else 'desktop'))
        if pending and pending.get('id'):
            workflow = pending
            command_reply = pending['ack']
    if command_reply is None and not skip_retrieval and not payload.get('phone'):
        command_reply = await run_in_threadpool(run_command, text, local_pc_command_allowed(cfg, payload), cfg.get('assistant_name', 'Sakura'), 'phone' if payload.get('phone') else ('ai-vtuber' if payload.get('ai_vtuber') else 'desktop')) if not payload.get('screen_reaction') else None
    if command_reply is None and not skip_retrieval and not payload.get('screen_reaction') and local_pc_command_allowed(cfg,payload):
        # An explicit "agent: ..." goal becomes a reviewable Agent task, never an
        # immediate action. Ordinary conversation is unaffected.
        from agent_handoff import start as start_agent_task
        handoff = await run_in_threadpool(start_agent_task, text)
        if handoff:
            if llm:await run_in_threadpool(llm.remember_exchange,text,handoff['reply'])
            return handoff
    if not command_reply and not skip_retrieval and not payload.get('screen_reaction'):
        from factual_grounding import gpu_memory_lookup
        command_reply = await run_in_threadpool(gpu_memory_lookup, text)
    if not command_reply and not skip_retrieval and not payload.get('screen_reaction') and not payload.get('ai_vtuber'):
        from current_information import lookup_with_context
        command_reply, pending_weather = await run_in_threadpool(
            lookup_with_context, text, getattr(app.state, 'pending_weather_date', None), cfg.get('news_area',''))
        app.state.pending_weather_date = pending_weather
    elif command_reply:
        app.state.pending_weather_date = None
    if command_reply:
        screen_image = None
        avatar_image = None
        camera_image = None
    if avatar_image is not None and screen_image is None:
        return JSONResponse({"error": "Enable screen viewing to share the avatar image."}, 400)
    if avatar_image is not None:
        import base64, binascii
        try:
            if not isinstance(avatar_image, str) or len(avatar_image) > 2_000_000:
                raise ValueError()
            if not base64.b64decode(avatar_image, validate=True).startswith(b"\xff\xd8\xff"):
                raise ValueError()
        except (ValueError, binascii.Error):
            return JSONResponse({"error": "Invalid avatar image."}, 400)
    screen_text = ""
    if screen_image is not None:
        import base64
        import binascii
        if not isinstance(screen_image, str) or len(screen_image) > 4_000_000:
            return JSONResponse({"error": "Screen snapshot is too large or invalid."}, 400)
        try:
            image_bytes = base64.b64decode(screen_image, validate=True)
        except (ValueError, binascii.Error):
            return JSONResponse({"error": "Invalid screen snapshot."}, 400)
        if not image_bytes.startswith(b"\xff\xd8\xff"):
            return JSONResponse({"error": "Screen snapshot must be a JPEG image."}, 400)
        vision_status = await run_in_threadpool(get_vision_status)
        if not vision_status["ready"] and payload.get('screen_source')=='virtual_room':
            # OCR cannot identify furniture. Keep grounded layout context and
            # disclose unavailable vision rather than inventing room features.
            screen_image=None;screen_frames=None
        elif not vision_status["ready"]:
            import ocr
            if not ocr.engine_name():
                return JSONResponse({"error": vision_status["message"]}, 503)
            try:
                screen_text = await run_in_threadpool(lambda: ocr.read_bytes(image_bytes)["text"])
            except (ValueError, OSError, RuntimeError):
                # A snapshot Windows cannot decode, or an OCR engine with no language
                # pack, leaves the screen unreadable: say so instead of failing the turn.
                return JSONResponse({"error": "I could not read this screen snapshot and the vision model is not ready. "
                                              + vision_status["message"]}, 503)
            if not screen_text.strip():
                return JSONResponse({"error": "No readable text was found on this screen and the vision model is not ready. "
                                              + vision_status["message"]}, 503)
            # Text-only evidence: keep the JPEG out of the request, or the runtime
            # would route it to the vision model that is not ready.
            screen_image = None
            screen_frames = None

    audio_context = ""
    if (screen_image or screen_text) and not command_reply and payload.get('screen_source')!='virtual_room':
        from screen_audio import listener as audio_listener
        audio_context = audio_listener.context()

    live_context = {}
    if attached:live_context['attachments']=attached
    if audio_context: live_context["audio_context"] = audio_context
    if screen_frames: live_context["screen_frames"] = screen_frames
    if screen_text: live_context["screen_text"] = screen_text
    if camera_image: live_context['camera_image'] = camera_image
    agent_brief=_agent_task_brief(payload)

    # LLM response
    if command_reply:
        reply = command_reply
        # A sequence acknowledgement is not the result; do not store it as the exchange.
        if llm and not workflow:
            await run_in_threadpool(llm.remember_exchange, text, reply)
    elif payload.get('screen_reaction'):
        if not screen_image:
            return JSONResponse({'error': 'Enable screen viewing first.'}, 400)
        try:
            if payload.get('screen_check'):
                reply = await run_in_threadpool(llm.screen_reaction, screen_image, True, return_details=True, **live_context)
            else:
                reply = await run_in_threadpool(llm.screen_reaction, screen_image, cohost=bool(payload.get('ai_vtuber')), return_details=True, game_watch=payload.get('game_watch') is True, **live_context)
        except Exception as exc:
            message = str(exc)
            if llm.gemini_api_key:
                message = message.replace(llm.gemini_api_key, '[redacted]')
            return JSONResponse({'error': f'Screen vision failed: {message}'}, 502)
    else:
        if payload.get('ai_vtuber'):live_context['cohost']=True
        game_name=payload.get('game_name')
        if isinstance(game_name,str) and game_name.strip():
            live_context['game_name']=game_name.strip()[:100]
        # Only the conversation call carries the task brief: screen reactions use a separate
        # signature and keep observations out of conversation memory.
        if agent_brief:live_context['agent_task']=agent_brief
        from personal_features import features
        extra=[];prefs=features().settings()
        from avatar_room import ACTIONS
        room=payload.get('avatar_room')
        if (cfg.get('conversation_mode','friend')=='friend' and not features().guest()
                and not getattr(app.state,'tracking_only',False) and isinstance(room,list)):
            allowed_room=[name for name in ACTIONS if name in room]
            if allowed_room:live_context['avatar_scene']=allowed_room
        observed=payload.get('camera_expression')
        if prefs.get('camera_style') and not features().guest():
            from camera_style import describe
            hint=describe(observed,has_image=bool(camera_image))
            if hint:extra.append(hint)
        shared=payload.get('shared_context')
        if prefs.get('shared_context') and isinstance(shared,list) and not features().guest():
            quoted=[{'speaker':str(row.get('speaker','Peer'))[:60],'text':str(row.get('text',''))[:500]} for row in shared[:6] if isinstance(row,dict)]
            if quoted:extra.append('Manually shared collab messages: '+json.dumps(quoted))
        if extra:live_context['observation_context']='\n'.join(extra)

        # Built inside the request, next to the mode it pairs with, because the conversation-mode
        # instruction quotes panel routes and must know which panel is asking.
        if llm:llm.agent_surface=(str(payload.get('surface') or '')=='agent')
        live_context['app_context']={
            'mode':'Agent' if str(payload.get('surface') or '')=='agent' else ('AI VTuber cohost within Companion' if payload.get('ai_vtuber') else 'Companion'),
            'native_desktop': payload.get('surface') in ('companion', 'agent') and not payload.get('phone'),
            'desktop_image_in_request': bool(screen_image and payload.get('screen_source') != 'virtual_room'),
            'avatar':str(cfg.get('selected_model') or '').replace('\\','/').split('/')[-1][:120]}
        from model_identity import identity_reply
        live_context['app_context']['llm']=identity_reply('what model are you using?',llm,cfg).get('model_identity',{})
        from avatar_room import room_context, requested_action
        room_state=room_context(payload.get('room_context')) if not features().guest() and not getattr(app.state,'tracking_only',False) else None
        if room_state:
            room_state['visual_snapshot']=bool(screen_image and payload.get('screen_source')=='virtual_room')
            room_state['exploration_requested']=requested_action(text)=='explore'
            live_context['app_context']['room']=room_state
        if payload.get('screen_source')=='virtual_room':live_context['app_context']['image_source']='virtual room renderer, not the desktop or a physical camera'
        reply = await run_in_threadpool(llm.chat, text, screen_image, avatar_image, **live_context) if avatar_image or live_context or agent_brief else await run_in_threadpool(llm.chat, text, screen_image)

    from user_address import address_text
    if isinstance(reply,str):reply=address_text(reply,'none' if payload.get('ai_vtuber') else cfg.get('user_address','sir'))
    if not reply:
        from llm import LLM
        language=getattr(llm,'reply_language','English')
        return JSONResponse({'error':LLM._generation_failure(language)},503)
    game_result=None
    if isinstance(reply,dict):
        game_result=reply.get('game_result')
        reply=reply['reply']
    if offer_search and not attached and not payload.get('screen_reaction') and not payload.get('camera_reaction'):
        from search_confirmation import search_consent
        reply=search_consent.offer(text,reply,getattr(llm,'reply_language','English'))
    
    # OpenAmika-style: the model emits a register-key tag (e.g. casual_shy). The avatar reads
    # coarse visual moods, so map the tag through visual_mood instead of comparing it to them.
    # A command reply never went through the model, so it must not inherit a stale tag.
    from companion_studio_settings import EMOTIONS, visual_mood
    emotion_tag = getattr(llm, 'last_emotion_tag', None) if not command_reply else None
    if emotion_tag not in EMOTIONS:
        emotion_tag = None
    if emotion_tag:
        reply_mood = visual_mood(emotion_tag)
    else:
        reply_mood=getattr(llm,'last_reply_mood',None) if not command_reply else None
        if reply_mood not in ('surprised','sparkle'):
            from companion_emotions import reply_emotion
            from avatar_room import wants_exploration
            reply_mood=reply_emotion(text,reply,exploring=wants_exploration(text) and isinstance(payload.get('avatar_room'),list) and 'explore' in payload['avatar_room'])
    avatar_motion=None
    if game_result:
        avatar_motion = game_result
    from persona_grounding import greeting
    if not avatar_motion and not command_reply and not payload.get('screen_reaction') and greeting(text) and payload.get('avatar_can_greet') is True and not getattr(app.state,'tracking_only',False):
        avatar_motion='greeting_wave'
    if not avatar_motion and not command_reply and not payload.get('screen_reaction') and payload.get('avatar_can_chest_tap') is True and not getattr(app.state,'tracking_only',False):
        from avatar_gestures import conversational_gesture
        avatar_motion=conversational_gesture(text,reply,get_settings().get('conversation_mode','friend'))
    workflow_public = ({'id': workflow['id'], 'steps': workflow['steps']} if workflow else None)
    from avatar_room import requested_action
    explicit_room_action=requested_action(text)
    room_action=explicit_room_action or getattr(llm,'last_avatar_plan',None)
    if (not command_reply and not payload.get('screen_reaction') and not avatar_motion
            and (explicit_room_action or cfg.get('conversation_mode','friend')=='friend') and not features().guest()
            and isinstance(payload.get('avatar_room'),list) and room_action in payload['avatar_room']):
        from avatar_room import ACTIONS
        if room_action in ACTIONS:avatar_motion='room:'+room_action
    if payload.get('defer_audio'):
        from tts import polish_spoken_text
        return {"reply": reply, "speech_reply":polish_spoken_text(reply), "audio": None, "voice_error": None, "game_result":game_result,"avatar_motion":avatar_motion,"emotion":reply_mood,"workflow":workflow_public}

    # TTS → file (no local playback — browser handles it)
    audio_url = None
    voice_error = None
    try:
        path = await tts.speak_to_file_async(reply, emotion=emotion_tag)
        if path:
            audio_url = f"/audio/{os.path.basename(path)}"
    except Exception as exc:
        voice_error = str(exc)
        print(f"  ⚠️  TTS error: {exc}")

    return {"reply": reply, "audio": audio_url, "voice_error": voice_error, "game_result":game_result,
            "voice_notice": speech_notice(path) if audio_url else None,"avatar_motion":avatar_motion,"emotion":reply_mood,
            "workflow":workflow_public}


async def _strict_reply(evidence,payload):
    from tts import polish_spoken_text
    from persona_grounding import greeting
    result={'reply':evidence.text,'audio':None,'voice_error':None,'avatar_motion':None,'game_result':None,
            **evidence.public(),'response_policy': 'Astra Strict Mode' if get_settings().get('response_restriction_level','medium')=='strict' else 'Medium'}
    if evidence.method in ('built-in conversation','nonfactual conversation'):
        result['response_kind']='conversation'
    # Authored greetings still drive the existing speech-synchronised FBX wave.
    if (evidence.method == 'built-in conversation' and greeting(payload.get('text',''))
            and payload.get('avatar_can_greet') is True
            and not payload.get('screen_reaction') and not payload.get('camera_reaction')
            and not getattr(app.state,'tracking_only',False)):
        result['avatar_motion']='greeting_wave'
    if payload.get('defer_audio'):
        result['speech_reply']=polish_spoken_text(evidence.text)
    elif tts:
        try:
            path=await tts.speak_to_file_async(evidence.text)
            if path:result['audio']='/audio/'+os.path.basename(path)
        except Exception:
            result['voice_error']='Speech is unavailable.'
    return result


@app.post('/api/chat/attachments')
async def upload_chat_attachment(file: UploadFile = File(...)):
    from chat_attachments import MAX_BYTES,extract_attachment,attachments
    data=await file.read(MAX_BYTES+1)
    await file.close()
    try:item=await run_in_threadpool(extract_attachment,file.filename,data)
    except ValueError as error:return JSONResponse({'error':str(error)},400)
    receipt=attachments.put(item)
    from memory_archaeology import capture_saved
    saved=await run_in_threadpool(capture_saved,'screenshot' if item['kind']=='image' else 'document','attachment:'+receipt['id']+':'+item['name'],'attachment')
    if saved:receipt['archaeology_save']=saved
    return receipt


@app.delete('/api/chat/attachments/{token}')
async def remove_chat_attachment(token:str):
    from chat_attachments import attachments
    attachments.remove(token)
    return {'ok':True}


def local_pc_command_allowed(cfg, payload):
    """Generic Companion actions run locally. Paired phone commands have their own allowlist."""
    return bool(cfg.get('computer_control_enabled', False) and not payload.get('phone'))

@app.post('/api/commands/decide')
async def decide_companion_command(payload:dict):
    from command_approval import consume
    if llm is None or EDITION=='vtuber' or getattr(app.state,'tracking_only',False):return JSONResponse({'error':'PC commands require Companion AI mode.'},409)
    if set(payload)-{'id','approved','surface'} or type(payload.get('approved')) is not bool:return JSONResponse({'error':'Invalid action decision.'},400)
    # The Agent panel sends its surface so a work refusal points at its own goal box instead of
    # telling the user to leave the panel they are already in.
    agent_surface=str(payload.get('surface') or '')=='agent'
    try:
        action=consume(payload.get('id'),payload['approved'])
        if action is None:return {'reply':'Cancelled. The PC action was not run.'}
        text,channel,bindings=action;cfg=get_settings()
        if cfg.get('conversation_mode')=='friend':
            from conversation_modes import teacher_prompt
            return {'reply':teacher_prompt(agent=agent_surface),'mode_required':'teacher','mode_guide':'teacher'}
        if not local_pc_command_allowed(cfg,{'phone':channel=='phone'}):return JSONResponse({'error':'Computer access is disabled.'},403)
        from assistant_commands import background_sequence, run_command
        # An approved sequence reports each step instead of staying silent until the last.
        pending=await run_in_threadpool(background_sequence,text,True,cfg.get('assistant_name','Sakura'),channel,bindings)
        if pending and pending.get('id'):
            return {'reply':pending['ack'],'workflow':{'id':pending['id'],'steps':pending['steps']}}
        reply=await run_in_threadpool(run_command,text,True,cfg.get('assistant_name','Sakura'),channel,bindings)
        return {'reply':reply or 'No supported PC action matched. Nothing was run.'}
    except ValueError as error:return JSONResponse({'error':str(error)},400)


desktop_transcript = None
if EDITION != "vtuber" and os.environ.get("SAKURA_CHAT_DIRECTORY"):
    from desktop_transcript import DesktopTranscript
    desktop_transcript = DesktopTranscript(os.environ["SAKURA_CHAT_DIRECTORY"], live=True)


@app.get("/api/unity/desktop-transcript")
async def desktop_chat_page(request: Request, before: int = 0):
    from local_api_security import desktop_access_allowed
    from personal_features import features
    if not desktop_access_allowed(request) or desktop_transcript is None or features().guest():
        return JSONResponse({"error": "Desktop chat history unavailable."}, 403)
    if not 0 <= before < 2**63:
        return JSONResponse({"error": "Invalid history cursor."}, 400)
    return await run_in_threadpool(desktop_transcript.page, before)


@app.post("/api/unity/desktop-transcript")
async def save_local_exchange(request: Request, payload: dict):
    """Unity answers some app-help and vision questions without calling the LLM."""
    from local_api_security import desktop_access_allowed
    from personal_features import features
    if not desktop_access_allowed(request) or desktop_transcript is None or features().guest():
        return JSONResponse({"error": "Desktop chat history unavailable."}, 403)
    await run_in_threadpool(desktop_transcript.append, payload.get("question"), payload.get("answer"),
                            desktop_transcript.epoch)
    return {"ok": True}


@app.post("/api/chat")
async def chat(payload: dict):
    from personal_features import features
    archive = desktop_transcript
    save = (archive is not None and payload.get("surface") == "companion"
            and not any(payload.get(k) for k in ("phone", "screen_reaction", "camera_reaction", "screen_observation", "ai_vtuber"))
            and not features().guest())
    epoch = archive.epoch if save else None
    question = payload.get("text")
    from llm import bind_turn_epoch, release_turn_epoch
    # Everything this request writes to memory must belong to the epoch it started
    # under; Clear memory bumps the epoch so a late local or model reply is dropped.
    turn = bind_turn_epoch(llm) if llm is not None else None
    try:
        result = await _answer_chat(payload)
        if save and isinstance(result, dict) and not result.get("error") and not features().guest():
            try:
                await run_in_threadpool(archive.append, question, result.get("reply"), epoch)
            except (OSError, sqlite3.Error):
                result["transcript_unsaved"] = True
        return result
    finally:
        if turn is not None:
            release_turn_epoch(turn)


async def _answer_chat(payload: dict):
    from response_evidence import Evidence, retrieve, threshold, response_answer
    text=payload.get('text')
    if not isinstance(text,str) or not text.strip():
        return JSONResponse({'error':'empty message'},400)
    from personal_features import features
    if features().guest():
        try:return await run_in_threadpool(features().guest_reply,llm,text)
        except ValueError as error:return JSONResponse({'error':str(error)},400)
    if payload.get('camera_question'):
        if EDITION=='vtuber' or getattr(app.state,'tracking_only',False):
            return JSONResponse({'error':'Camera questions need Sakura Companion.'},409)
        import base64, binascii
        image=payload.get('camera_image')
        try:
            if not isinstance(image,str) or not 4<=len(image)<=1_000_000:raise ValueError()
            if not base64.b64decode(image,validate=True).startswith(b'\xff\xd8\xff'):raise ValueError()
        except (ValueError,binascii.Error):
            return JSONResponse({'error':'Take a fresh camera image first.'},400)
        if llm is None or not (await run_in_threadpool(get_vision_status))['ready']:
            return JSONResponse({'error':'Load a vision model in Companion on the PC. For Sakura Local AI, load its matching vision projector.'},503)
        try:
            answer=await run_in_threadpool(llm.answer_camera_question,image,text,payload.get('camera_context'))
        except Exception:
            return JSONResponse({'error':'The vision model could not answer. Check the model on the PC and retry.'},502)
        return {'reply':answer,'speech_reply':answer,'audio':None,'response_kind':'camera_question'}
    if EDITION != 'vtuber' and not getattr(app.state,'tracking_only',False) and not any(payload.get(key) for key in
            ('attachments','screen_reaction','camera_reaction','screen_observation','ai_vtuber')):
        from assistant_commands import paired_power_or_game, phone_pc_reply
        phone=bool(payload.get('phone'))
        reply=None
        if phone and payload.get('_phone_identity'):
            from agent_handoff import goal_for
            goal=goal_for(text)
            if goal:
                from assistant_commands import _can_use_paired_pc
                if not _can_use_paired_pc(get_settings(), True):
                    reply='Enable Teacher mode, computer access, and phone system tools on the PC first.'
                else:
                    from agent_runtime import runtime
                    # Requests can queue work, but only the interactive Agent panel can plan and approve it.
                    workspace=BASE_DIR/'desktop-profile'/'phone-agent-workspace'
                    workspace.mkdir(parents=True,exist_ok=True)
                    task=await run_in_threadpool(runtime.new_run,goal,str(workspace),phone_task=True)
                    reply='Task queued in Sakura Agent on the PC. Open Recent tasks to plan it and approve each workspace step. Task ID: '+task['id']
        if reply is None:
            reply=await run_in_threadpool(paired_power_or_game,text,get_settings,phone,payload.get('_phone_identity'))
        if phone and reply is None:
            reply=await run_in_threadpool(phone_pc_reply,text,get_settings)
        if reply is not None:
            return {'reply':reply,'speech_reply':reply,'audio':None,'response_kind':'pc_action'}
    if (payload.get('surface') in ('companion','agent') and not payload.get('phone')
            and not any(payload.get(key) for key in ('attachments','screen_reaction','camera_reaction','screen_observation','ai_vtuber'))):
        from conversation_modes import feature_help
        guide = feature_help(text)
        if guide:
            if llm:await run_in_threadpool(llm.remember_exchange,text,guide)
            return {'reply':guide,'speech_reply':guide,'audio':None,'response_kind':'feature_help'}
    # "I have the new api key" opens the field instead of describing where it lives.
    from api_key_chat import key_request, open_reply
    if key_request(text):
        if payload.get('phone'):
            # A phone cannot open the PC's settings window, so it names the screen instead.
            reply='Add the key in Settings, AI and LLM on the PC. The phone uses the PC account.'
            return {'reply':reply,'speech_reply':reply,'audio':None,'response_kind':'settings'}
        reply=open_reply()
        return {'reply':reply,'speech_reply':reply,'audio':None,'response_kind':'settings','open_api_key':True}
    from conversation_modes import work_recall_request
    from memory_archaeology import service as archaeology_service
    archive=archaeology_service() if work_recall_request(text) else None
    if archive and archive.enabled() and not any(payload.get(k) for k in ('screen_reaction','camera_reaction','screen_observation')):
        timeline=await run_in_threadpool(archive.recall,text,5)
        lines=[]
        for day in timeline['timeline']:
            for saved in day['saves']:
                label=saved['topic'] or saved['url_or_path'];reason=saved['context_answer']
                lines.append(day['day']+' (UTC): '+label+(' — your note: '+reason if reason else ' — no reason recorded')+(' [AI-suggested tags]' if saved['tag_origin']=='suggested' else ''))
        if lines:return {'reply':'Your saved context:\n'+'\n'.join(lines),'archaeology':timeline,'classification':'User-provided saved context; suggested tags are not evidence','response_kind':'conversation'}
    cfg=get_settings()
    # The Agent panel labels its own requests, so refusals and guidance can point at the controls
    # the user is actually looking at rather than the Companion panel.
    agent_surface=str(payload.get('surface') or '')=='agent'
    # Resolve pronouns before both the approval gate and command execution.
    # Background observations must not replace the user's conversational target.
    if not any(payload.get(key) for key in ('screen_reaction','camera_reaction','screen_observation')):
        from assistant_tools import DeviceContext
        if not hasattr(app.state,'device_context'):app.state.device_context=DeviceContext()
        channel='phone' if payload.get('phone') else ('ai-vtuber' if payload.get('ai_vtuber') else 'desktop')
        try:followup=app.state.device_context.resolve(text,channel,cfg.get('assistant_name','Sakura'))
        except ValueError as error:
            return {'reply':str(error),'audio':None,'response_kind':'clarification'}
        if followup:
            text=followup
            payload={**payload,'text':followup}
    # A Drive document is read here, before the reply, so the model quotes the file itself.
    # An unreadable or missing file is answered plainly instead of letting the model describe it.
    # An already-attached file wins: "summarize this file" means the attachment, not a Drive search.
    if not payload.get('attachments'):
        from drive_chat import open_document, current_document
        channel = 'phone' if payload.get('phone') else ('ai-vtuber' if payload.get('ai_vtuber') else 'desktop')
        opened = await run_in_threadpool(open_document, text, channel)
        if opened and opened.get('final'):
            reply = opened.get('reply', '')
            return {'reply': reply, 'speech_reply': reply, 'audio': None, 'response_kind': 'conversation'}
        document = (opened or {}).get('attachment') or current_document(channel)
        if document:
            from chat_attachments import attachments as attachment_store
            payload['attachments'] = [*payload.get('attachments', []), attachment_store.put(document)]
    from avatar_expression_command import request_from_speech as expression_request
    expression=expression_request(text,cfg.get('assistant_name','Sakura'))
    if expression:
        reply=('I’ll clear the active manual expressions.' if expression['clear'] else
               f'I’ll try the {expression["label"]} expression on the loaded model.')
        return {'reply':reply,'speech_reply':reply,'audio':None,'voice_error':None,
                'avatar_expression':expression,'response_kind':'action'}
    # A drawn image is a GPU task, so it is handed to the Agent comfy tools rather than answered by
    # the language model (which has no image path and refuses). This runs in both Friend and Teacher
    # mode, but the GPU steps (comfy.start, image.generate) still follow the Agent approval policy:
    # they pause for review in Ask/Balanced mode, and run without a prompt when the policy is Full.
    if not any(payload.get(k) for k in ('screen_reaction','camera_reaction','screen_observation','ai_vtuber','attachments')):
        from agent_runtime import IMAGE_CREATION_REQUEST
        if IMAGE_CREATION_REQUEST.search(text):
            from teacher_agent_chat import teacher_agent_chat
            image_reply=await run_in_threadpool(teacher_agent_chat.image_request,text,cfg,llm,payload)
            if image_reply is not None:
                image_reply['speech_reply']=image_reply.get('reply','')
                if llm:await run_in_threadpool(llm.remember_exchange,text,image_reply['reply'])
                return image_reply
    if not any(payload.get(k) for k in ('screen_reaction','camera_reaction','screen_observation','ai_vtuber')):
        from conversation_modes import mode_command,mode_help,work_request,teacher_prompt,MODE_PATH
        # Use saved application state on every turn, including after a worker
        # was replaced by game/vision routing. Dialogue is not mode authority.
        if llm:llm.conversation_mode=cfg.get('conversation_mode','friend')
        switch=mode_command(text)
        if switch:
            save_settings({'conversation_mode':switch})
            if llm:llm.conversation_mode=switch
            reply=switch.title()+' mode is on. '+('Tell me what you want to work on.' if switch=='teacher' else 'We can chat naturally.')
            return {'reply':reply,'speech_reply':reply,'audio':None,'conversation_mode':switch,'mode_guide':switch}
        if mode_help(text):
            reply=cfg.get('conversation_mode','friend').title()+' mode is currently on. Friend is for conversation; Teacher is for tasks and step-by-step help. '+MODE_PATH
            return {'reply':reply,'speech_reply':reply,'audio':None,'mode_guide':'teacher'}
        if cfg.get('conversation_mode')=='friend' and work_request(text):
            reply=teacher_prompt(agent=agent_surface)
            if llm:await run_in_threadpool(llm.remember_exchange,text,reply)
            return {'reply':reply,'speech_reply':reply,'audio':None,'mode_required':'teacher','mode_guide':'teacher'}
        from conversation_modes import appearance_repair_request
        if cfg.get('conversation_mode')=='teacher' and appearance_repair_request(text):
            reply='I’ll check the selected model’s texture files and decoding, preserving its original colours and your saved edits.'
            return {'reply':reply,'speech_reply':reply,'audio':None,'avatar_ui_action':'check_textures','conversation_mode':'teacher'}
        import re
        if re.fullmatch(r"\s*(?:you(?:'re| are)|we(?:'re| are)|i(?:'m| am))\s+(?:already\s+)?(?:in\s+)?(?:a\s+)?(?:teacher|friend)\s+mode[.!? ]*",text,re.I):
            selected=cfg.get('conversation_mode','friend')
            reply=selected.title()+' mode is currently on.'
            return {'reply':reply,'speech_reply':reply,'audio':None,'conversation_mode':selected,'mode_guide':selected}
        try:
            from booking_workflow import handle as booking_handle
            booking=await run_in_threadpool(booking_handle,text,
                'phone' if payload.get('phone') else 'desktop',
                allow_new=cfg.get('conversation_mode','friend')=='teacher')
        except (OSError,TimeoutError) as error:
            return {'reply':'I could not read the travel/shopping request: '+str(error)[:200],'audio':None}
        if booking:
            if booking.get('needs_teacher'):
                reply=teacher_prompt(agent=agent_surface)
                if llm:await run_in_threadpool(llm.remember_exchange,text,reply)
                return {'reply':reply,'speech_reply':reply,'audio':None,'mode_required':'teacher',
                        'mode_guide':'teacher','booking_workflow':booking.get('booking_workflow')}
            if llm:await run_in_threadpool(llm.remember_exchange,text,booking.get('reply',''))
            return booking
    if not any(payload.get(k) for k in ('screen_reaction','camera_reaction','screen_observation','ai_vtuber')):
        from hardware_details import answer
        hardware_cfg=dict(cfg)
        if not local_pc_command_allowed(cfg,payload):hardware_cfg['computer_control_enabled']=False
        hardware_reply=await run_in_threadpool(answer,text,hardware_cfg)
        if hardware_reply is not None:
            hardware_reply['speech_reply']=hardware_reply['reply']
            if llm:await run_in_threadpool(llm.remember_exchange,text,hardware_reply['reply'])
            return hardware_reply
    from teacher_agent_chat import teacher_agent_chat
    task_reply=None if payload.get('phone') else await run_in_threadpool(teacher_agent_chat.handle,text,cfg,llm,payload)
    if task_reply is not None:
        task_reply['speech_reply']=task_reply['reply']
        if llm:await run_in_threadpool(llm.remember_exchange,text,task_reply['reply'])
        return task_reply
    if get_settings().get('response_restriction_level')=='off':
        if llm:llm.response_restriction_level='off'
        from search_confirmation import search_consent
        background=any(payload.get(key) for key in ('screen_reaction','camera_reaction','screen_observation'))
        has_files=bool(payload.get('attachments'))
        if has_files:search_consent.clear()
        approval=None if background or has_files else await run_in_threadpool(search_consent.respond,text)
        from learned_answers import learned_answers
        learned=None if background or has_files or approval is not None else await run_in_threadpool(learned_answers.recall,text)
        resolved=approval if approval is not None else learned.text if learned else None
        result=await _chat_core(payload,resolved_reply=resolved,skip_retrieval=resolved is not None,offer_search=not background and approval is None)
        if isinstance(result,dict):
            result.update(response_kind=result.get('response_kind') or 'conversation',response_policy='Normal')
            if learned:result.update(learned.public(),response_kind='factual',learned_answer=True)
        return result
    preflight=await _chat_core(payload,skip_retrieval=True,preflight=True)
    if preflight is not None:return preflight
    if (payload.get('attachments') or payload.get('screen_image')) and not (payload.get('screen_reaction') or payload.get('camera_reaction')):
        # The evidence stage reads text only. An attachment or a screen snapshot used to be
        # validated here and then dropped, because nothing below can hand an image to a model.
        # The ordinary chat path reads both, and the restriction level still governs the reply.
        # Screen reactions stay suppressed in restricted mode, which is deliberate.
        if llm:llm.response_restriction_level=cfg.get('response_restriction_level','medium')
        result=await _chat_core(payload)
        if isinstance(result,dict):
            result['response_kind']=result.get('response_kind') or 'conversation'
            result['response_policy']=('Astra Strict Mode' if cfg.get('response_restriction_level','medium')=='strict' else 'Medium')
        return result
    cfg=get_settings();cfg['_pending_weather']=getattr(app.state,'pending_weather_date',None)
    cfg['_cohost']=bool(payload.get('ai_vtuber'));minimum=threshold(cfg)
    if llm:llm.evidence_confidence_threshold=minimum
    memory=getattr(llm,'trusted_memory',[]) if llm else []
    if not isinstance(memory,list):memory=[]
    if payload.get('screen_reaction') or payload.get('camera_reaction'):
        result=await _strict_reply(Evidence('[QUIET]',method='unverified visual inference suppressed'),{'defer_audio':True})
        return result
    # A PC action is reviewed before it runs, exactly as in off mode. Without this the
    # evidence stage called run_command directly and executed desktop actions unapproved.
    try:
        from command_approval import required as approval_required, propose as propose_action
        needs_review=bool(local_pc_command_allowed(cfg,payload) and approval_required(text,cfg))
        if needs_review:
            identifier=propose_action(text,'phone' if payload.get('phone') else ('ai-vtuber' if payload.get('ai_vtuber') else 'desktop'))
    except ImportError:
        # VTuber mode ships without the desktop modules, so there is nothing to review.
        needs_review=False
    except ValueError as error:
        return {'reply':str(error),'audio':None,'response_kind':'clarification'}
    if needs_review:
        return {'reply':'Review this PC action before it runs: '+text,'audio':None,'command_approval':identifier}
    try:
        raw=await run_in_threadpool(retrieve,text,cfg,memory,allow_actions=not payload.get('phone'))
    except Exception:
        raw=None
    if isinstance(raw,Evidence) and raw.method=='weather/news retrieval':
        app.state.pending_weather_date=getattr(raw,'pending_weather',None)
    if isinstance(raw,Evidence) and raw.memory_eligible(minimum) and llm:
        recorder=getattr(llm,'remember_evidence',None)
        stored=await run_in_threadpool(recorder,raw) if callable(recorder) else False
        if stored is True and raw.classification=='User-provided' and cfg.get('response_restriction_level','medium')!='strict':
            # Saved as the user's own words. Nothing was verified, so the reply acknowledges it
            # instead of relabelling the statement as a fact or refusing to answer at all.
            acknowledgement="I've noted what you told me."
            await run_in_threadpool(llm.remember_exchange,text,acknowledgement)
            return await _strict_reply(Evidence(acknowledgement,'Inference',0,
                                                [{'title':'Your statement','kind':'user'}],'nonfactual conversation'),payload)
    evidence=await run_in_threadpool(response_answer,raw,minimum,text,cfg,llm)
    # No call to _chat_core's action/generation path, llm.chat or _request here.
    return await _strict_reply(evidence,payload)


@app.get('/api/companion/agent-tasks/{identifier}')
async def companion_agent_status(identifier:str):
    if EDITION=='vtuber' or get_settings().get('conversation_mode')!='teacher' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Task controls are available in Companion Teacher mode.'},409)
    from personal_features import features
    if features().guest():return JSONResponse({'error':'Task controls are unavailable in guest mode.'},403)
    from teacher_agent_chat import teacher_agent_chat
    try:return teacher_agent_chat.status(identifier)
    except ValueError as error:return JSONResponse({'error':str(error)},404)

@app.get('/api/companion/agent-tasks')
async def companion_agent_list():
    if EDITION=='vtuber' or get_settings().get('conversation_mode')!='teacher' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Task controls are available in Companion Teacher mode.'},409)
    from personal_features import features
    if features().guest():return JSONResponse({'error':'Task controls are unavailable in guest mode.'},403)
    from teacher_agent_chat import teacher_agent_chat
    return teacher_agent_chat.controls.handle('list my tasks',get_settings(),llm,{})

@app.post('/api/companion/agent-tasks/{identifier}/control')
async def companion_agent_control(identifier:str,payload:dict):
    if EDITION=='vtuber' or get_settings().get('conversation_mode')!='teacher' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Task controls are available in Companion Teacher mode.'},409)
    from personal_features import features
    if features().guest():return JSONResponse({'error':'Task controls are unavailable in guest mode.'},403)
    if set(payload)-{'operation','confirmation'}:return JSONResponse({'error':'Unexpected task-control fields.'},400)
    from teacher_agent_chat import teacher_agent_chat
    try:
        if payload.get('operation')=='inspect':
            await run_in_threadpool(teacher_agent_chat.prepare_inspection,identifier,'Inspect the selected task webpage.',llm)
            return teacher_agent_chat.controls.reply(teacher_agent_chat.agent.state(identifier),'Live inspection prepared. Review any pending action below.')
        return await run_in_threadpool(teacher_agent_chat.controls.control,identifier,payload.get('operation'),llm,payload.get('confirmation'))
    except (ValueError,OSError) as error:return JSONResponse({'error':str(error)},400)

@app.post('/api/companion/agent-tasks/{identifier}/page-action')
async def companion_agent_page_action(identifier:str,payload:dict):
    if EDITION=='vtuber' or get_settings().get('conversation_mode')!='teacher' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Task controls are available in Companion Teacher mode.'},409)
    from personal_features import features
    if features().guest():return JSONResponse({'error':'Task controls are unavailable in guest mode.'},403)
    if set(payload)-{'tool','arguments'} or not isinstance(payload.get('arguments'),dict):return JSONResponse({'error':'Choose a task-page action and its arguments.'},400)
    from teacher_agent_chat import teacher_agent_chat
    try:return await run_in_threadpool(teacher_agent_chat.page_action,identifier,payload.get('tool'),payload['arguments'],llm)
    except (ValueError,OSError) as error:return JSONResponse({'error':str(error)},400)

@app.get('/api/companion/agent-tasks/{identifier}/preview')
async def companion_agent_preview(identifier:str, request: Request):
    if not _started_locally(request):
        return JSONResponse({'error': 'Open task previews from this app.'}, 403)
    if EDITION=='vtuber' or get_settings().get('conversation_mode')!='teacher' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Task views are available in Companion Teacher mode.'},409)
    from personal_features import features
    if features().guest():return JSONResponse({'error':'Task views are unavailable in guest mode.'},403)
    from teacher_agent_chat import teacher_agent_chat
    try:
        teacher_agent_chat.agent.state(identifier)
        image=await run_in_threadpool(teacher_agent_chat.agent.local_browser.preview,identifier)
        return Response(image,media_type='image/png',headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
    except ValueError as error:return JSONResponse({'error':str(error)},404)

@app.post('/api/companion/agent-tasks/{identifier}/decide')
async def companion_agent_decide(identifier:str,payload:dict):
    if get_settings().get('conversation_mode')!='teacher' or not llm or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Switch to Teacher mode to approve this task.'},409)
    from personal_features import features
    if features().guest():return JSONResponse({'error':'Task controls are unavailable in guest mode.'},403)
    from teacher_agent_chat import teacher_agent_chat
    try:return teacher_agent_chat.decide(identifier,payload.get('action'),payload.get('approved'),llm)
    except ValueError as error:return JSONResponse({'error':str(error)},400)

@app.post('/api/companion/agent-tasks/{identifier}/schedule')
async def companion_agent_schedule(identifier:str,payload:dict):
    if get_settings().get('conversation_mode')!='teacher' or getattr(app.state,'tracking_only',False):
        return JSONResponse({'error':'Switch to Teacher mode to approve the schedule.'},409)
    from personal_features import features
    if features().guest():return JSONResponse({'error':'Task controls are unavailable in guest mode.'},403)
    from teacher_agent_chat import teacher_agent_chat
    try:return teacher_agent_chat.schedule(identifier,payload.get('approved'))
    except ValueError as error:return JSONResponse({'error':str(error)},400)


@app.post("/api/tts/speak")
async def generate_reply_speech(payload: dict):
    text = payload.get('text', '')
    if not isinstance(text, str) or not text.strip() or len(text) > 30000:
        return JSONResponse({'error': 'Speech text is empty or too long.'}, 400)
    if not tts:
        return JSONResponse({'error': 'Speech is unavailable.'}, 503)
    avatar_gender = payload.get('avatar_gender')
    if avatar_gender not in (None, 'female', 'male'):
        return JSONResponse({'error': 'Invalid avatar voice selection.'}, 400)
    try:
        from companion_performance import sentence_performance
        from personal_features import features
        requested_emotion = payload.get('emotion')
        if requested_emotion is None:
            from companion_studio_settings import EMOTIONS
            tag = getattr(llm, 'last_emotion_tag', None)
            requested_emotion = tag if tag in EMOTIONS else None
        performance = (sentence_performance(text, requested_emotion)
                       if EDITION != 'vtuber' and not getattr(app.state, 'tracking_only', False) and not features().guest() else None)
        voice = tts
        if payload.get('pronunciation_applied') is True:
            import copy
            voice = copy.copy(tts)
            voice._pronunciation_applied = True
        options = {'emotion': performance['key']} if performance else {}
        if avatar_gender:
            options['avatar_gender'] = avatar_gender
        continuation = None
        if (payload.get('first_sentence') is True and voice.backend == 'kokoro'
                and not voice.rvc_model and EDITION != 'vtuber'):
            from companion_performance import split_first_sentence
            text, continuation = split_first_sentence(text)
        path = await voice.speak_to_file_async(text, **options)
        result = {'audio': f'/audio/{os.path.basename(path)}' if path else None,
                  'voice_notice': speech_notice(path), 'performance': performance}
        if path and continuation:
            result.update(first_text=text, continuation=continuation)
        return result
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, 400)
    except Exception as exc:
        return JSONResponse({'error': str(exc)}, 503)


@app.post('/api/assistant/greeting')
async def assistant_greeting(generated:int=0):
    if getattr(app.state,'tracking_only',False):return {'reply':'','audio':None}
    if generated:
        if llm is None:return JSONResponse({'error':'Choose an AI model before starting a greeting.'},409)
        try:
            reply=await run_in_threadpool(llm.startup_greeting)
        except Exception as error:
            return JSONResponse({'error':f'Startup greeting failed: {error}'},503)
        if not reply:return JSONResponse({'error':'The selected AI model returned no greeting.'},503)
        return {'reply':reply,'audio':None}
    from user_address import greeting
    return {'reply':greeting(get_settings().get('user_address','sir')),'audio':None}


@app.get('/api/tts/kokoro')
async def kokoro_status():
    from kokoro_speech import status
    return status()


@app.post('/api/tts/kokoro')
async def prepare_kokoro(startup: bool = False):
    if startup:
        from voice_catalog import uses_kokoro
        if not uses_kokoro(get_settings().get('selected_voice')):
            return {'phase': 'skipped'}
    from kokoro_speech import prepare
    try:return await run_in_threadpool(prepare)
    except RuntimeError as exc:return JSONResponse({'error':str(exc)},503)


@app.post('/api/voice-changer/convert')
async def convert_vtuber_microphone(audio: UploadFile = File(...)):
    """Convert one spoken microphone segment using the selected local RVC voice."""
    if not getattr(app.state, 'tracking_only', False):
        return JSONResponse({'error': 'The RVC voice changer is available in VTuber mode.'}, 409)
    if not tts or not tts.rvc_model or not tts.selected_preset_id.startswith('rvc_'):
        return JSONResponse({'error': 'Select an installed [RVC] voice from the top voice selector first.'}, 409)
    suffix = Path(audio.filename or 'microphone.wav').suffix.lower()
    if suffix not in {'.wav', '.mp3', '.ogg', '.webm', '.flac', '.m4a'}:
        return JSONResponse({'error': 'Unsupported microphone audio format.'}, 400)
    data = await audio.read(12 * 1024 * 1024 + 1)
    if not data or len(data) > 12 * 1024 * 1024:
        return JSONResponse({'error': 'Audio segment must be between 1 byte and 12 MB.'}, 413)
    source_path = AUDIO_DIR / f'vtuber_voice_input_{uuid.uuid4().hex}{suffix}'
    converted_path = None
    try:
        source_path.write_bytes(data)
        converted_path = await run_in_threadpool(tts._apply_rvc_conversion, str(source_path))
        if not converted_path or not Path(converted_path).is_file():
            return JSONResponse({'error': 'RVC did not produce converted audio.'}, 503)
        return Response(Path(converted_path).read_bytes(), media_type='audio/wav')
    except Exception as exc:
        return JSONResponse({'error': str(exc)}, 503)
    finally:
        source_path.unlink(missing_ok=True)
        if converted_path:
            Path(converted_path).unlink(missing_ok=True)


@app.post('/api/voice-changer/speak')
async def speak_vtuber_microphone(audio: UploadFile = File(...)):
    """Transcribe a mic utterance locally and speak it through the selected built-in voice."""
    global stt, stt_task
    if not getattr(app.state, 'tracking_only', False):
        return JSONResponse({'error': 'Microphone voice playback is available in VTuber mode.'}, 409)
    if not tts or tts.selected_preset_id.startswith('rvc_'):
        return JSONResponse({'error': 'Select a built-in voice for speech playback.'}, 409)
    suffix = Path(audio.filename or 'microphone.wav').suffix.lower()
    if suffix != '.wav':
        return JSONResponse({'error': 'Built-in voice mode expects microphone WAV audio.'}, 400)
    data = await audio.read(12 * 1024 * 1024 + 1)
    if not data or len(data) > 12 * 1024 * 1024:
        return JSONResponse({'error': 'Audio segment must be between 1 byte and 12 MB.'}, 413)

    if stt is None:
        if stt_loader is None:
            return JSONResponse({'error': 'Local speech recognition is unavailable.'}, 503)
        if stt_task is None or stt_task.done():
            stt_task = asyncio.create_task(asyncio.to_thread(stt_loader))
        try:
            await asyncio.shield(stt_task)
        except Exception as exc:
            return JSONResponse({'error': f'Could not load local speech recognition: {exc}'}, 503)
    if stt is None:
        return JSONResponse({'error': 'Local speech recognition is unavailable. Check the app log.'}, 503)

    try:
        import io
        import numpy as np
        import soundfile as sf
        samples, sample_rate = sf.read(io.BytesIO(data), dtype='float32', always_2d=False)
        samples = np.asarray(samples, dtype=np.float32)
        if samples.ndim > 1:
            samples = samples.mean(axis=1)
        if sample_rate != 16000 and samples.size:
            target_count = max(1, round(samples.size * 16000 / sample_rate))
            samples = np.interp(np.linspace(0, samples.size - 1, target_count),
                                np.arange(samples.size), samples).astype(np.float32)
        from config import voice_language
        input_language='hi' if voice_language(get_settings().get('selected_voice','')) in ('Hindi','Hinglish') else 'en'
        text = await run_in_threadpool(stt.transcribe, samples, input_language)
        if not text:
            return JSONResponse({'error': 'No clear speech was recognized. Try speaking a little closer to the microphone.'}, 422)

        import copy
        voice = copy.copy(tts)
        voice.set_voice_preset(tts.selected_preset_id)
        voice.set_rvc_model(None)
        output_path = await voice.speak_to_file_async(text)
        if not output_path or not Path(output_path).is_file():
            return JSONResponse({'error': 'The selected built-in voice did not produce audio.'}, 503)
        media_type = 'audio/mpeg' if Path(output_path).suffix.lower() == '.mp3' else 'audio/wav'
        return Response(Path(output_path).read_bytes(), media_type=media_type)
    except Exception as exc:
        return JSONResponse({'error': str(exc)}, 503)
    finally:
        if 'output_path' in locals() and output_path:
            Path(output_path).unlink(missing_ok=True)


@app.post('/api/voice-changer/prepare')
async def prepare_vtuber_rvc_voice():
    """Start the local RVC worker and preload the currently selected model."""
    if not getattr(app.state, 'tracking_only', False):
        return JSONResponse({'error': 'RVC microphone voice is available in VTuber mode.'}, 409)
    if not tts or not tts.rvc_model or not tts.selected_preset_id.startswith('rvc_'):
        return JSONResponse({'error': 'Select an installed [RVC] voice from the top voice selector first.'}, 409)
    from rvc_manager import ensure_rvc_service
    import requests
    try:
        await run_in_threadpool(ensure_rvc_service)
        response = await run_in_threadpool(requests.post,
            f'{RVC_SERVER_URL.rstrip("/")}/load-model',
            data={'model': os.path.basename(tts.rvc_model)}, timeout=180)
        if response.status_code != 200:
            try: detail = response.json().get('detail') or response.json().get('error')
            except ValueError: detail = response.text[:300]
            return JSONResponse({'error': detail or f'RVC model could not load ({response.status_code}).'}, 503)
        return {'ok': True, 'model': os.path.basename(tts.rvc_model)}
    except Exception as exc:
        return JSONResponse({'error': f'RVC model could not load: {exc}'}, 503)


@app.post('/api/voice-changer/stop')
async def stop_vtuber_voice_changer():
    from rvc_manager import stop_rvc_service
    await run_in_threadpool(stop_rvc_service)
    return {'ok': True}


@app.post("/api/stt")
async def speech_to_text(audio: UploadFile = File(...)):
    """Receive audio blob from browser mic, transcribe with Whisper."""
    global stt_task
    preparing = stt_task is not None and not stt_task.done()
    if stt is None and stt_task is not None and stt_task.done():
        # A load that failed once (a network blip, a busy disk) must not leave the microphone
        # dead for the rest of the session; the next recording gets a fresh attempt.
        stt_task = None
    if stt is None and stt_task is None and stt_loader is not None:
        stt_task = asyncio.create_task(asyncio.to_thread(stt_loader))
    if stt is None and stt_task is not None and not stt_task.done():
        await asyncio.shield(stt_task)
        if preparing and stt is None and stt_loader and not getattr(app.state, 'tracking_only', False):
            if stt_task is None or stt_task.done():
                stt_task = asyncio.create_task(asyncio.to_thread(stt_loader))
            await asyncio.shield(stt_task)
    if stt is None:
        return JSONResponse({"error": "STT not available"}, 503)

    # Save uploaded audio to temp file
    suffix = ".webm" if "webm" in (audio.content_type or "") else ".wav"
    tmp = AUDIO_DIR / f"stt_input_{uuid.uuid4().hex}{suffix}"
    content = await audio.read(20*1024*1024+1)
    if len(content)>20*1024*1024:return JSONResponse({'error':'Audio upload must be under 20 MB.'},413)
    if suffix == ".webm":
        tmp.write_bytes(content)

    # Convert webm → wav if needed (using ffmpeg or soundfile)
    wav_path = tmp.with_suffix(".wav")
    if suffix == ".webm":
        try:
            import subprocess
            import shutil
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                from audio_decode import decode_audio
                import soundfile as sf
                decoded=await asyncio.to_thread(decode_audio,content)
                sf.write(str(wav_path),decoded,16000,subtype='PCM_16')
            else:
                converted = subprocess.run(
                [ffmpeg, "-y", "-i", str(tmp), "-af", "highpass=f=80,lowpass=f=7000,afftdn=nf=-25",
                 "-ar", "16000", "-ac", "1", str(wav_path)],
                capture_output=True, timeout=15,
                )
                if converted.returncode != 0 or not wav_path.exists() or wav_path.stat().st_size < 100:
                    raise RuntimeError('Could not decode microphone audio.')
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            wav_path.unlink(missing_ok=True)
            return JSONResponse({"error": str(exc)}, 422)
    else:
        wav_path = tmp

    from speaker_profiles import accepts_microphone
    import io
    wav_bytes = content if suffix == ".wav" else wav_path.read_bytes()
    if not await run_in_threadpool(accepts_microphone,wav_bytes):
        tmp.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)
        return {"text":"","speaker_rejected":True,'speaker_message':'Speech was captured, but your voice profile did not match or the recogniser is unavailable. Open Voice & speech → Recognised voices and re-record a clear sentence using this microphone.'}

    # Transcribe
    import numpy as np
    import soundfile as sf
    try:
        audio_data, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
        if not len(audio_data):
            return {"text": ""}
        if len(audio_data.shape) > 1:
            audio_data = audio_data.mean(axis=1)  # mono
        if sr!=16000:
            count=max(1,round(len(audio_data)*16000/sr))
            audio_data=np.interp(np.linspace(0,len(audio_data)-1,count),np.arange(len(audio_data)),audio_data).astype(np.float32)
        from config import voice_language
        input_language='hi' if voice_language(get_settings().get('selected_voice','')) in ('Hindi','Hinglish') else 'en'
        text = await run_in_threadpool(stt.transcribe,audio_data,input_language)
        return {"text": text}
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, 500)
    finally:
        tmp.unlink(missing_ok=True)
        wav_path.unlink(missing_ok=True)


# Rate limiter for /api/clear: max 1 clear per 2 seconds per process.
# This is defense-in-depth; the endpoint is loopback-only and requires
# modal confirmation in Unity, but a rate limit prevents UI-spam edge cases.
_clear_history_timestamps = deque(maxlen=5)  # keep last 5 timestamps


def _clear_history_rate_limit():
    """Return True if this call is allowed, False if too soon."""
    now = asyncio.get_event_loop().time()
    _clear_history_timestamps.append(now)
    # Allow if fewer than 1 in the last 2 seconds
    while _clear_history_timestamps[0] < now - 2:
        _clear_history_timestamps.popleft()
    return len(_clear_history_timestamps) <= 1


@app.post("/api/clear")
async def clear_history():
    if llm is None:return JSONResponse({"error":"Chat is unavailable in tracking-only mode."},409)
    # Rate limit: at most one clear per 2 seconds.
    if not _clear_history_rate_limit():
        return JSONResponse({"error":"Clear memory on cooldown; please wait and try again."},429)
    # Clear the model state first: this bumps its memory epoch without waiting
    # for any model generation in flight, so later replies cannot restore memory.
    await run_in_threadpool(llm.clear_history)
    from chat_attachments import attachments
    attachments.clear()
    from search_confirmation import search_consent
    search_consent.clear()
    if desktop_transcript is not None:
        await run_in_threadpool(desktop_transcript.clear)
    return {"ok": True}


@app.post("/api/refresh-memory")
async def refresh_memory():
    if llm is None:return JSONResponse({"error":"Memory is unavailable in tracking-only mode."},409)
    from starlette.concurrency import run_in_threadpool
    count = await run_in_threadpool(llm.refresh_memory)
    if desktop_transcript is not None:
        return {"ok": True, "messages": count, "message": "Chat is saved on this computer until you clear it."}
    return {"ok": True, "messages": count, "message": "Chat lasts only for this app session and clears when you exit." if not llm.persist_memory else "Memory refreshed."}


@app.get("/api/long-term-memory")
async def long_term_memory_status(request: Request):
    """What the persistent ledger holds, and how it is searched."""
    if not _started_locally(request):
        return JSONResponse({'error':'Memory details can only be read from this computer.'},403)
    if llm is None:return JSONResponse({"error":"Memory is unavailable in tracking-only mode."},409)
    return llm.memory_report()


@app.get("/api/relationship")
async def relationship_status(request: Request):
    """The pacing numbers this app derived locally, and what each one came from."""
    if not _started_locally(request):
        return JSONResponse({'error':'Conversation state can only be read from this computer.'},403)
    if llm is None:return JSONResponse({"error":"Conversation state is unavailable in tracking-only mode."},409)
    return llm.relationship_report()


MAX_CARD_UPLOAD = 17_000_000   # base64 of the largest card file character_cards will read


def _card_bytes(payload):
    """The base64 file body the picker sent, or a refusal that says why."""
    import base64
    encoded = str(payload.get('data') or '')
    if not 1 <= len(encoded) <= MAX_CARD_UPLOAD:
        return None, 'Choose a card file of up to 12 MB.'
    try:
        raw = base64.b64decode(encoded, validate=False)
    except Exception:
        return None, 'That file could not be read as card data.'
    if not raw:
        return None, 'That file is empty.'
    return raw, None


@app.get('/api/personas')
async def personas_status(request: Request):
    """The shipped persona plus every card imported on this PC."""
    if not _started_locally(request):
        return JSONResponse({'error': 'Personas can only be read from this computer.'}, 403)
    if llm is None:
        return JSONResponse({'error': 'Personas are unavailable in tracking-only mode.'}, 409)
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(llm.persona_status)


@app.get('/api/companion/group')
async def companion_group_cast(request: Request):
    from companion_dialogue import group_cast
    from personal_features import features
    from starlette.concurrency import run_in_threadpool

    if not _started_locally(request):
        return JSONResponse({'error': 'Group chat is available on this computer.'}, 403)
    if llm is None or getattr(app.state, 'tracking_only', False) or features().guest():
        return JSONResponse({'error': 'Group chat requires Companion AI.'}, 409)
    cast = await run_in_threadpool(group_cast, llm)
    return {'items': [{'id': key, 'name': role[0]} for key, role in cast.items()]}


@app.post('/api/companion/group/turn')
async def companion_group_turn(request: Request, payload: dict):
    from companion_dialogue import group_turn
    from personal_features import features
    from starlette.concurrency import run_in_threadpool

    if not _started_locally(request):
        return JSONResponse({'error': 'Group chat is available on this computer.'}, 403)
    if llm is None or getattr(app.state, 'tracking_only', False) or features().guest():
        return JSONResponse({'error': 'Group chat requires Companion AI.'}, 409)
    try:
        replies = await run_in_threadpool(
            group_turn, llm, payload.get('participants'), payload.get('text'), payload.get('history', []))
    except ValueError as error:
        return JSONResponse({'error': str(error)}, 400)
    except requests.RequestException:
        return JSONResponse({'error': 'The AI provider could not reply. Check Settings > AI & LLM.'}, 502)
    return {'replies': replies}


@app.post('/api/personas/import')
async def personas_import(request: Request, payload: dict):
    if not _started_locally(request):
        return JSONResponse({'error': 'Cards can only be imported on this computer.'}, 403)
    if llm is None:
        return JSONResponse({'error': 'Personas are unavailable in tracking-only mode.'}, 409)
    raw, problem = _card_bytes(payload)
    if raw is None:
        return JSONResponse({'error': problem}, 400)
    from starlette.concurrency import run_in_threadpool
    result = await run_in_threadpool(llm.persona_import, raw, str(payload.get('file_name') or '')[:160])
    return JSONResponse(result, 200 if result.get('ok') else 400)


@app.post('/api/personas/activate')
async def personas_activate(request: Request, payload: dict):
    if not _started_locally(request):
        return JSONResponse({'error': 'Personas can only be changed from this computer.'}, 403)
    if llm is None:
        return JSONResponse({'error': 'Personas are unavailable in tracking-only mode.'}, 409)
    persona_id = payload.get('persona_id')
    if not isinstance(persona_id, (str, type(None))) or (persona_id and not re.fullmatch(r'[a-z0-9_-]{1,60}', str(persona_id))):
        return JSONResponse({'error': 'Choose one of the personas this app listed.'}, 400)
    from starlette.concurrency import run_in_threadpool
    result = await run_in_threadpool(llm.persona_activate, persona_id)
    return JSONResponse(result, 200 if result.get('ok') else 400)


@app.post('/api/personas/delete')
async def personas_delete(request: Request, payload: dict):
    if not _started_locally(request):
        return JSONResponse({'error': 'Personas can only be changed from this computer.'}, 403)
    if llm is None:
        return JSONResponse({'error': 'Personas are unavailable in tracking-only mode.'}, 409)
    persona_id = str(payload.get('persona_id') or '')
    if not re.fullmatch(r'[a-z0-9_-]{1,60}', persona_id):
        return JSONResponse({'error': 'Choose one of the personas this app listed.'}, 400)
    from starlette.concurrency import run_in_threadpool
    result = await run_in_threadpool(llm.persona_delete, persona_id)
    return JSONResponse(result, 200 if result.get('ok') else 400)


@app.post('/api/personas/export')
async def personas_export(request: Request, payload: dict):
    """Write the stored sheet back out as a V2 JSON card and report the path on this PC."""
    if not _started_locally(request):
        return JSONResponse({'error': 'Cards can only be exported from this computer.'}, 403)
    if llm is None:
        return JSONResponse({'error': 'Personas are unavailable in tracking-only mode.'}, 409)
    persona_id = str(payload.get('persona_id') or '')
    if not re.fullmatch(r'[a-z0-9_-]{1,60}', persona_id):
        return JSONResponse({'error': 'Choose one of the personas this app listed.'}, 400)
    from starlette.concurrency import run_in_threadpool
    result = await run_in_threadpool(llm.persona_export, persona_id)
    return JSONResponse(result, 200 if result.get('ok') else 400)


@app.post("/api/long-term-memory/search")
async def long_term_memory_search(request: Request, payload: dict):
    if not _started_locally(request):
        return JSONResponse({'error':'Memory can only be searched from this computer.'},403)
    if llm is None or not getattr(llm,'long_term_memory',False) or llm.memory_store is None:
        return {'ok':True,'results':[],'enabled':False,'note':'Long-term memory is off, so nothing is kept after the app closes.'}
    query=str(payload.get('query') or '')
    if not 1<=len(query)<=300:return JSONResponse({'error':'Use a query of 1-300 characters.'},400)
    limit=min(20,max(1,int(payload.get('limit') or 6)))
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(llm.memory_store.search,query,limit)


# ── ComfyUI installer ──────────────────────────────────────────
@app.get('/api/comfy/install')
async def comfy_install_state():
    import comfy_tools
    return {'plan': await run_in_threadpool(comfy_tools.install_plan), 'state': comfy_tools.install_state()}


@app.post('/api/comfy/install')
async def comfy_install(request: Request, payload: dict):
    """Start the pinned portable download in the background; the consent is what opens it."""
    import comfy_tools
    if not _started_locally(request):
        return JSONResponse({'error': 'ComfyUI can only be installed from this computer.'}, 403)
    if payload.get('consent') is not True:
        return JSONResponse({'error': 'Sakura will not start a ComfyUI download without an explicit yes.'}, 400)
    return await run_in_threadpool(comfy_tools.install_start)


@app.post('/api/comfy/install/cancel')
async def comfy_install_cancel(request: Request):
    import comfy_tools
    if not _started_locally(request):
        return JSONResponse({'error': 'ComfyUI can only be installed from this computer.'}, 403)
    return comfy_tools.install_cancel()


# ── entry point ────────────────────────────────────────────────
def _agent_cloud_choice(provider):
    """Validated cloud settings for a provider with a saved key, or None when it cannot plan.

    Only the provider selected in Settings carries its own model name and endpoint, so any other
    provider falls back to the default model documented in cloud_api. Providers with no default
    (openrouter, groq, xai, compatible) stay out of the list until typed in Settings.
    """
    from cloud_api import PROVIDERS, validate
    from urllib.parse import urlsplit
    if not isinstance(provider, str) or provider not in PROVIDERS: return None
    cfg = get_settings()
    LOOPBACK = ('127.0.0.1','::1','localhost')
    configured = cfg.get('llm_provider', '') == provider
    # A proxy on this PC keeps its endpoint, model and saved key after chat moves back to a local
    # model, and loopback traffic never leaves the machine, so it may plan without being the
    # selected provider. A remote custom endpoint still needs to be chosen in Settings first.
    endpoint = str(cfg.get('cloud_endpoint', ''))
    try:
        saved_host = urlsplit(endpoint).hostname
    except ValueError:
        # The settings file is hand-editable, and a malformed saved endpoint must leave this
        # provider unoffered rather than break every read of the planner list.
        return None
    local_proxy = provider == 'compatible' and not configured and saved_host in LOOPBACK
    use_settings = configured or local_proxy
    model = cfg.get('cloud_model', '') if use_settings else PROVIDERS[provider][1]
    endpoint = endpoint if use_settings else ''
    try: base, model, vision = validate(provider, model, endpoint,
                                        cfg.get('cloud_vision', False) if configured else None)
    except ValueError: return None
    if not model: return None
    from credentials import get_cloud_key
    try: key = get_cloud_key(provider, base)
    except (OSError, ValueError): return None
    if not key: return None
    return {'provider': provider, 'model': model, 'key': key, 'endpoint': base,
            'vision': bool(vision), 'local': urlsplit(base).hostname in LOOPBACK}

def _phone_local_model():
    from game_startup import snapshot, decision
    cfg=get_settings()
    plan=decision(cfg,snapshot())
    if plan['blocked']:raise ValueError(plan['reason'])
    selected=_agent_model_for('ollama')
    if plan['active']:
        selected.configure_local(plan['model'],cfg.get('ollama_models_folder',''),False,
                                 cfg.get('ollama_context',4096),cfg.get('local_timeout',20))
    selected.fallback_enabled=False
    return selected


def _agent_model_for(choice='current'):
    if choice=='auto':
        from model_choice import ModelChoice
        from agent_runtime import runtime
        candidates={}
        for row in _agent_provider_status():
            if row.get('ready') and row.get('id')!='auto':
                try:candidates[row['id']]=_agent_model_for(row['id'])
                except ValueError:continue
        return ModelChoice(runtime.store_path.parent/'model-routing.json').select('chat',candidates)[1]
    if choice=='strata' and getattr(llm,'provider',None)=='strata':
        return copy.copy(llm)
    if choice=='current':return llm
    if choice=='ollama' or (isinstance(choice,str) and choice.startswith('ollama:')):
        if not llm or getattr(llm,'tracking_only',False):raise ValueError('Local AI is unavailable while tracking-only mode is active.')
        cfg=get_settings();model_name=cfg.get('ollama_model',llm.model)
        if choice.startswith('ollama:'):
            model_name=choice.partition(':')[2]
            if model_name not in _agent_local_model_names(cfg):raise ValueError('That local model is not installed in Sakura’s selected Ollama folder. Refresh the Agent and choose an installed model.')
        if not cfg.get('ollama_models_folder','').strip():
            from ollama_runtime import ensure_default_server
            if not ensure_default_server(retry=True):
                raise ValueError('Ollama could not start. Check that Ollama is installed or select the model folder in Local AI.')
        selected=copy.copy(llm)
        selected.configure_local(model_name,cfg.get('ollama_models_folder',''),
            cfg.get('gemini_fallback_enabled',False),cfg.get('ollama_context',4096),cfg.get('local_timeout',20))
        selected.provider='ollama';return selected
    if choice=='gemini':
        if not llm or not llm.gemini_api_key:raise ValueError('Google Gemini is not configured. Add a Gemini API key in Sakura Settings > AI first.')
        selected=copy.copy(llm);selected.provider='gemini';return selected
    cloud=_agent_cloud_choice(choice)
    if cloud is not None:
        if not llm:raise ValueError('Load the AI model in Sakura Settings > AI before choosing a cloud planner.')
        selected=copy.copy(llm)
        selected.configure_cloud(cloud['provider'],cloud['model'],cloud['key'],cloud['endpoint'],cloud['vision'])
        return selected
    raise ValueError('Choose an installed local model, Google Gemini, or a cloud provider with a saved API key in Settings > AI.')

def _agent_provider_status():
    if not llm:return []
    cfg=get_settings()
    configured=str(cfg.get('ollama_model',llm.model));names=_agent_local_model_names(cfg)
    from ollama_runtime import _bundled_executable
    usable=not getattr(llm,'tracking_only',False) and bool(_bundled_executable())
    providers=[{'id':'ollama','label':'Configured local model · '+configured,'ready':usable and
                (configured in names or configured+':latest' in names)}]
    providers.extend({'id':'ollama:'+name,'label':'Local · '+name,'ready':usable} for name in names if name!=configured)
    providers.append({'id':'gemini','label':'Google Gemini · '+str(llm.gemini_model),'ready':bool(llm.gemini_api_key)})
    from cloud_api import PROVIDERS
    if getattr(llm,'provider',None)=='strata':
        providers.append({'id':'strata','label':'Strata · '+str(llm.cloud_model),'ready':True})
    for provider in PROVIDERS:
        if provider=='strata' and getattr(llm,'provider',None)=='strata':continue
        cloud=_agent_cloud_choice(provider)
        if cloud:providers.append({'id':cloud['provider'],'label':('This PC · ' if cloud['local'] else 'Cloud · ')+cloud['provider']+' · '+cloud['model'],'ready':True})
    return providers

def _complete_ollama_manifest(store, manifest):
    """Reject orphaned tags without loading weights or starting a server."""
    import json
    try:
        if manifest.stat().st_size > 4 * 1024 * 1024:
            return False
        data = json.loads(manifest.read_bytes())
        if not isinstance(data['layers'], list) or not data['layers']:
            return False
        for entry in [data['config'], *data['layers']]:
            digest = entry['digest']
            if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
                return False
            blob = store / 'blobs' / digest.replace(':', '-')
            if not blob.is_file() or blob.stat().st_size != entry['size']:
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _agent_local_model_names(settings):
    from ollama_runtime import default_models_store
    folder=Path(settings.get('ollama_models_folder') or default_models_store()).expanduser()
    if not folder.is_absolute():folder=BASE_DIR/folder
    names=set()
    for root in (folder/'manifests-v2',folder/'manifests'):
        if not root.is_dir():continue
        for manifest in root.rglob('*'):
            if not manifest.is_file():continue
            parts=manifest.relative_to(root).parts
            library=next((index for index,part in enumerate(parts) if part=='library'),None)
            if library is None or len(parts)<library+3:continue
            model='/'.join(parts[library+1:-1]);tag=parts[-1]
            if (model and re.fullmatch(r'[A-Za-z0-9._-]{1,100}',tag)
                    and not re.fullmatch(r'[a-f0-9]{64}',tag)
                    and _complete_ollama_manifest(folder, manifest)):
                names.add(model+':'+tag)
    return sorted(names,key=str.casefold)

def _agent_voice_transcribe(audio):
    if stt is None:raise ValueError('Load Sakura speech recognition before transcribing voice memos.')
    return stt.transcribe(audio)

if EDITION!='vtuber':
    from companion_speakers import install as install_companion_speakers
    install_companion_speakers(app,lambda:not getattr(app.state,'tracking_only',False) and not __import__('personal_features').features().guest())
    app.include_router(gui_server.archaeology_router(lambda:llm,_started_locally,lambda:not getattr(app.state,'tracking_only',False)))
    from companion_features import router as companion_features_router
    app.include_router(companion_features_router(_started_locally,lambda:not getattr(app.state,'tracking_only',False),lambda:llm,_phone_local_model))
    from companion_studio_api import router as companion_studio_router
    app.include_router(companion_studio_router(_started_locally,lambda:not getattr(app.state,'tracking_only',False),_agent_provider_status,get_settings,lambda:llm,_agent_model_for,chat,
        roles_allowed=lambda:not getattr(app.state,'game_model_active',False) and not getattr(llm,'game_resource_hold','')))
    from agent_api import agent_router
    app.include_router(agent_router(_agent_model_for,lambda:not getattr(app.state,'tracking_only',False) and not __import__('personal_features').features().guest(),_agent_provider_status,_agent_voice_transcribe))
from model_library import router as model_library_router
app.include_router(model_library_router(MODELS_DIR, _started_locally))
from scenery_assets import router as scenery_router
app.include_router(scenery_router(MODELS_DIR,_started_locally))
from model_library_confirm import router as model_library_confirm_router
app.include_router(model_library_confirm_router(_served_locally, _started_locally))
from local_model_library import router as local_model_library_router
app.include_router(local_model_library_router(MODELS_DIR, _started_locally))

@app.post('/api/game-mode/model')
async def game_mode_model(payload: dict):
    if type(payload.get('active')) is not bool:return JSONResponse({'error':'active must be true or false'},400)
    if not llm or EDITION=='vtuber' or getattr(app.state,'tracking_only',False):return JSONResponse({'error':'AI model switching requires Companion AI mode.'},409)
    setup=getattr(app.state,'local_setup',None)
    if setup is not None and not setup.done():await asyncio.shield(setup)
    cfg=get_settings();active=payload['active']
    if cfg.get('llm_provider')!='ollama':return {'ok':True,'model':None,'provider':cfg.get('llm_provider')}
    from game_startup import SMALL_MODEL
    model=((cfg.get('game_ollama_model') or SMALL_MODEL) if active else cfg['ollama_model'])
    try:
        if getattr(app.state,'game_cloud_fallback_active',False):
            app.state.game_model_active=active
            return {'ok':True,'model':model,'provider':getattr(llm,'provider',''),'cloud_fallback':True}
        from local_model_manager import model_details
        if active and cfg.get('game_ollama_model'):
            details=await run_in_threadpool(model_details,model,cfg.get('ollama_models_folder',''))
            if not details['vision']:raise ValueError('The game model must support vision for screen understanding. Select a vision model in AI settings.')
        plan=await prepare_game_local(cfg,active)
        app.state.game_model_active=active
        return {'ok':True,'model':model,'provider':getattr(llm,'provider','ollama'),
                'cloud_fallback':getattr(app.state,'game_cloud_fallback_active',False),'local_ai_paused':getattr(llm,'game_resource_hold',''),'game':plan}
    except Exception as error:return JSONResponse({'error':str(error)},400)


if __name__ == "__main__":
    print()
    print("  🌸 Sakura — Anime AI Assistant (GUI Mode)")
    print("  ──────────────────────────────────────────")
    print()
    gui_server.launch()


