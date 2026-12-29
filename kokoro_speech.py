"""Shared local Kokoro runtime. Speech stays local after the asset download."""
import hashlib
import os
from pathlib import Path
import re
import threading
import uuid
from config import BASE_DIR

ASSETS_DIR=BASE_DIR/'kokoro-assets'
# Only use an explicitly provisioned local cache. ensure_assets still verifies both hashes.
if os.name == 'nt' and any((BASE_DIR/flag).is_file() for flag in ('use-ssd-cache.flag','use-voice-cache.flag')) and os.environ.get('LOCALAPPDATA'):
    _ssd = Path(os.environ['LOCALAPPDATA'])/'SakuraFastCache'/'kokoro-assets'
    if all((_ssd/name).is_file() for name in ('kokoro-v1.0.int8.onnx','voices-v1.0.bin')):
        ASSETS_DIR = _ssd
ASSETS={
    'kokoro-v1.0.int8.onnx':(92361271,'6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb'),
    'voices-v1.0.bin':(28214398,'bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d'),
}
ASSET_URL='https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/'
_prepare_lock=threading.Lock()
_synthesis_lock=threading.Lock()
_engine=None
_status={'phase':'idle','progress':0,'message':'Local Kokoro loads when speech is first used.'}


def status():return dict(_status)


def _set(phase,message,progress=0):_status.update(phase=phase,message=message,progress=progress)


def _hash(path):
    digest=hashlib.sha256()
    with path.open('rb') as file:
        for chunk in iter(lambda:file.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def ensure_assets(*, allow_download=True):
    if allow_download:
        ASSETS_DIR.mkdir(parents=True,exist_ok=True)
    total=sum(size for size,_ in ASSETS.values());complete=0
    for name,(size,digest) in ASSETS.items():
        target=ASSETS_DIR/name
        _set('verifying','Verifying local Kokoro speech files…',round(complete/total*100))
        if target.is_file() and target.stat().st_size==size and _hash(target)==digest:
            complete+=size;continue
        if not allow_download:
            _set('idle','Kokoro speech files need setup before use.')
            return False
        import requests
        temporary=target.with_suffix(target.suffix+'.'+uuid.uuid4().hex+'.part')
        try:
            _set('downloading','Downloading local Kokoro speech files (about 121 MB)…',round(complete/total*100))
            with requests.get(ASSET_URL+name,stream=True,timeout=(15,60)) as response:
                response.raise_for_status();count=0
                with temporary.open('wb') as file:
                    for chunk in response.iter_content(1024*1024):
                        count+=len(chunk)
                        if count>size:raise RuntimeError('The Kokoro download exceeded its expected size.')
                        file.write(chunk);_set('downloading','Downloading local Kokoro speech files…',round((complete+count)/total*100))
            if temporary.stat().st_size!=size or _hash(temporary)!=digest:
                raise RuntimeError('Kokoro download verification failed. Retry the download.')
            temporary.replace(target);complete+=size
        finally:temporary.unlink(missing_ok=True)
    return True


def _voice_graph():
    # Optional local cache derived from the same pinned int8 weights. The
    # original model remains available if the cache is absent or damaged.
    candidate = ASSETS_DIR/'kokoro-float-local.onnx'
    try:
        if (ASSETS_DIR != BASE_DIR/'kokoro-assets' and candidate.stat().st_size == 292511243
                and _hash(candidate) == '4209ce2218949ed4643d439502b5e2394169e5d375577b35f1eb82d72c77e09d'):
            return candidate
    except OSError:
        pass
    return ASSETS_DIR/'kokoro-v1.0.int8.onnx'


class _AcceleratedVoice:
    """Start in parallel. CPU remains available while warming and after any failure."""
    def __init__(self, cpu):
        self.cpu = cpu
        self.worker = None
        threading.Thread(target=self._warm, daemon=True).start()

    def _warm(self):
        import atexit
        import subprocess
        import sys
        try:
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name('kokoro_cuda_worker.py')), str(ASSETS_DIR.parent)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            return
        atexit.register(proc.kill)
        try:
            self._exchange(proc, 'Hello!', voice='af_heart')
            self.worker = proc
        except Exception:
            proc.kill()

    @staticmethod
    def _exchange(proc, text, **options):
        import json
        import struct
        import numpy as np
        watchdog = threading.Timer(20, proc.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            proc.stdin.write(json.dumps(dict(text=text, **options)).encode('ascii') + b'\n')
            proc.stdin.flush()
            size, rate = struct.unpack('<II', proc.stdout.read(8))
            if not 0 < size <= 96000000 or size % 4 or rate != 24000:
                raise ValueError('Invalid audio frame')
            audio = np.frombuffer(proc.stdout.read(size), dtype='<f4')
            if audio.nbytes != size or not np.isfinite(audio).all() or not np.any(np.abs(audio) > 1e-5):
                raise ValueError('Incomplete or silent audio')
            return audio, rate
        finally:
            watchdog.cancel()

    def create(self, text, **options):
        # Calls after warmup are serialized by _synthesis_lock.
        proc = self.worker
        if proc is not None:
            try:
                return self._exchange(proc, text, **options)
            except Exception:
                self.worker = None
                proc.kill()
        return self.cpu.create(text, **options)



def _cuda_ready():
    """A moved or uninstalled CUDA distribution should not spawn a doomed worker."""
    if os.name != 'nt' or not os.environ.get('CUDA_PATH'):
        return False
    try:
        libs = Path((ASSETS_DIR.parent/'voice-cuda'/'cudnn-path.txt').read_text().strip())
        return (libs.is_absolute() and (Path(os.environ['CUDA_PATH'])/'bin').is_dir()
                and all((libs/name).is_file() for name in
                        ('cudnn64_9.dll','cudnn_ops64_9.dll','cudnn_adv64_9.dll','cudnn_cnn64_9.dll')))
    except (OSError, ValueError):
        return False


def prepare_cached():
    """Best-effort desktop prewarm. Never download, repair or write missing files."""
    try:
        return prepare(cached_only=True)['phase'] == 'ready'
    except RuntimeError:
        # A normal explicit preparation or speech attempt can retry.
        return False


def prepare(*, cached_only=False):
    global _engine
    with _prepare_lock:
        if _engine is not None:return status()
        try:
            if not ensure_assets(allow_download=not cached_only):
                return status()
            # Load the audio writer alongside the engine, before the first reply.
            import soundfile
            _set('loading','Loading local Kokoro voices…',100)
            import onnxruntime as ort
            from kokoro_onnx import Kokoro
            options=ort.SessionOptions()
            # Keep spare logical cores for the player and local chat. Avoid busy
            # waiting between short inference kernels on the provisioned desktop.
            cpus = os.cpu_count() or 4
            if ASSETS_DIR != BASE_DIR/'kokoro-assets':
                options.intra_op_num_threads=max(1,min(6,cpus//2))
                options.add_session_config_entry('session.intra_op.allow_spinning','0')
            else:
                options.intra_op_num_threads=max(1,min(4,cpus//4))
            options.inter_op_num_threads=1
            graph = _voice_graph()
            try:
                session=ort.InferenceSession(str(graph),sess_options=options,providers=['CPUExecutionProvider'])
            except Exception:
                if graph.name == 'kokoro-v1.0.int8.onnx':
                    raise
                session=ort.InferenceSession(str(ASSETS_DIR/'kokoro-v1.0.int8.onnx'),sess_options=options,providers=['CPUExecutionProvider'])
            engine=Kokoro.from_session(session,str(ASSETS_DIR/'voices-v1.0.bin'))
            if graph.name == 'kokoro-float-local.onnx' and _cuda_ready():
                engine = _AcceleratedVoice(engine)
            _engine = engine
            _set('ready','Local Kokoro is ready. Speech works offline.',100)
        except Exception as exc:
            _engine=None
            _set('error','Local Kokoro could not start: '+str(exc))
            raise RuntimeError(_status['message']) from None
        return status()


def _speech_edges(samples, rate):
    """Keep a short natural breath without stacking model padding on phrase pauses."""
    import numpy as np
    samples = np.asarray(samples, dtype=np.float32)
    if samples.ndim != 1 or not np.isfinite(samples).all():
        return samples
    spoken = np.flatnonzero(np.abs(samples) > .0005)
    if not spoken.size:
        return samples
    start = max(0, spoken[0] - round(rate * .025))
    stop = spoken[-1] + 1 + round(rate * .070)
    return samples[start:stop]


def render_speech(text,path,*,voice='af_heart',language='English',locale='en-us',rate='+0%',phrase_pause=None):
    prepare()
    import numpy as np
    import soundfile as sf
    match=re.fullmatch(r'([+-]?\d+)%',rate)
    percent=int(match[1]) if match else 0
    if language=='English' and locale not in {'en-us','en-gb'}:raise ValueError('Choose an English Kokoro voice.')
    if language in {'Hindi','Hinglish'}:locale='hi'
    try:
        # Bound CPU contention when the chat pipeline prefetches phrases while
        # face tracking and the renderer are active.
        with _synthesis_lock:
            if phrase_pause is None:
                samples,sample_rate=_engine.create(text,voice=voice,speed=max(.5,min(2,1+percent/100)),lang=locale)
            else:
                from companion_performance import speech_phrases
                chunks=[]
                for phrase, phrase_rate, pause in speech_phrases(text, percent, phrase_pause):
                    audio,sample_rate=_engine.create(phrase,voice=voice,speed=1+phrase_rate/100,lang=locale)
                    chunks.append(_speech_edges(audio, sample_rate))
                    if pause:
                        chunks.append(np.zeros(round(sample_rate*pause),dtype=np.float32))
                samples=np.concatenate(chunks)
        samples=np.asarray(samples,dtype=np.float32)
        if not samples.size or not np.isfinite(samples).all() or not np.any(np.abs(samples)>1e-5):
            raise RuntimeError('Kokoro returned empty or invalid speech.')
        sf.write(str(path),_speech_edges(samples, sample_rate),sample_rate,subtype='PCM_16')
        return str(path)
    except Exception:
        Path(path).unlink(missing_ok=True)
        raise
