"""Optional NDI video output using the user's installed NDI runtime.

Native calls and frame buffers stay on one worker thread. The synchronous send
API retains no caller-owned pixel buffers after returning.
"""
import ctypes
import os
from pathlib import Path
import queue
import re
import secrets
import sys
import threading
import time


INSTALL_URL = 'https://ndi.link/NDIRedistV6'
DLL_NAME = 'Processing.NDI.Lib.x64.dll'
_version_lock = threading.Lock()
_version_cache = None


def read_runtime_version(path):
    """Read the native version once per runtime file revision without starting NDI."""
    global _version_cache
    if not path:
        return '', None
    try:
        file = Path(path)
        stamp = file.stat()
        key = (str(file.resolve()), stamp.st_mtime_ns, stamp.st_size)
    except OSError:
        return '', None
    with _version_lock:
        if _version_cache is not None and _version_cache[0] == key:
            return _version_cache[1]
        library = None
        version, major = '', None
        try:
            library = ctypes.CDLL(key[0])
            library.NDIlib_version.argtypes = []
            library.NDIlib_version.restype = ctypes.c_char_p
            value = library.NDIlib_version()
            if value:
                version = value[:512].decode('utf-8', errors='replace')
                match = re.search(r'(?:^|\s)(\d+)\.\d+(?:\.\d+)*\s*$', version)
                if match:
                    major = int(match.group(1))
        except (OSError, AttributeError):
            pass
        result = version, major
        # Retain the handle with its version result. This cache holds one entry.
        _version_cache = key, result, library
        return result


def find_runtime():
    if sys.platform != 'win32' or ctypes.sizeof(ctypes.c_void_p) != 8:
        return None
    directories = []
    for version in (6, 5):
        value = os.environ.get(f'NDI_RUNTIME_DIR_V{version}')
        if value:
            directories.append(Path(value))
    # Check installer-written environment values even before this app restarts.
    import winreg
    for hive, key in ((winreg.HKEY_CURRENT_USER, 'Environment'),
                      (winreg.HKEY_LOCAL_MACHINE,
                       r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment')):
        try:
            with winreg.OpenKey(hive, key) as handle:
                for version in (6, 5):
                    try:
                        value, _ = winreg.QueryValueEx(handle, f'NDI_RUNTIME_DIR_V{version}')
                        directories.append(Path(os.path.expandvars(value)))
                    except OSError:
                        pass
        except OSError:
            pass
    program_files = Path(os.environ.get('ProgramFiles', r'C:\Program Files'))
    for vendor in ('NDI', 'NewTek'):
        for version in (6, 5):
            directories.extend((program_files/vendor/f'NDI {version} Runtime',
                                program_files/vendor/f'NDI {version} Runtime'/f'v{version}',
                                program_files/vendor/f'NDI {version} Tools'/'Runtime'))
    for directory in directories:
        for candidate in (directory/DLL_NAME, directory/'x64'/DLL_NAME):
            if candidate.is_file():
                return str(candidate.resolve())
    return None


class SendCreate(ctypes.Structure):
    _fields_ = [('p_ndi_name', ctypes.c_char_p), ('p_groups', ctypes.c_char_p),
                ('clock_video', ctypes.c_bool), ('clock_audio', ctypes.c_bool)]


class VideoFrame(ctypes.Structure):
    _fields_ = [('xres', ctypes.c_int), ('yres', ctypes.c_int),
                ('fourcc', ctypes.c_int), ('frame_rate_N', ctypes.c_int),
                ('frame_rate_D', ctypes.c_int), ('picture_aspect_ratio', ctypes.c_float),
                ('frame_format_type', ctypes.c_int), ('timecode', ctypes.c_int64),
                ('p_data', ctypes.POINTER(ctypes.c_uint8)),
                ('line_stride_in_bytes', ctypes.c_int), ('p_metadata', ctypes.c_char_p),
                ('timestamp', ctypes.c_int64)]


class NativeSender:
    def __init__(self, path, name, fps):
        self.lib = ctypes.CDLL(path)
        self.instance = None
        self.initialized = False
        self.fps = fps
        self.lib.NDIlib_initialize.argtypes = []
        self.lib.NDIlib_initialize.restype = ctypes.c_bool
        self.lib.NDIlib_destroy.argtypes = []
        self.lib.NDIlib_destroy.restype = None
        self.lib.NDIlib_send_create.argtypes = [ctypes.POINTER(SendCreate)]
        self.lib.NDIlib_send_create.restype = ctypes.c_void_p
        self.lib.NDIlib_send_destroy.argtypes = [ctypes.c_void_p]
        self.lib.NDIlib_send_destroy.restype = None
        self.lib.NDIlib_send_send_video_v2.argtypes = [ctypes.c_void_p, ctypes.POINTER(VideoFrame)]
        self.lib.NDIlib_send_send_video_v2.restype = None
        try:
            if not self.lib.NDIlib_initialize():
                raise RuntimeError('NDI runtime initialization failed. Check CPU/runtime compatibility.')
            self.initialized = True
            settings = SendCreate(name.encode('utf-8'), None, True, False)
            self.instance = self.lib.NDIlib_send_create(ctypes.byref(settings))
            if not self.instance:
                raise RuntimeError('NDI could not create a sender.')
        except Exception:
            self.close()
            raise

    def send(self, pixels, width, height):
        data = (ctypes.c_uint8*len(pixels)).from_buffer_copy(pixels)
        frame = VideoFrame(width, height, int.from_bytes(b'RGBA', 'little'),
                           self.fps, 1, width/height, 1, 0x7fffffffffffffff,
                           data, width*4, None, 0)
        self.lib.NDIlib_send_send_video_v2(self.instance, ctypes.byref(frame))

    def close(self):
        if self.instance:
            self.lib.NDIlib_send_destroy(self.instance)
            self.instance = None
        if self.initialized:
            self.lib.NDIlib_destroy()
            self.initialized = False


class NDIOutput:
    def __init__(self):
        self.lock = threading.RLock()
        self.frames = queue.Queue(maxsize=1)
        self.worker = None
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.enabled = False
        self.error = ''
        self.name = 'Sakura'
        self.fps = 30
        self.token = ''
        self.sent = 0
        self.last_frame = 0

    def status(self):
        runtime = find_runtime()
        version, major = read_runtime_version(runtime)
        return {'supported': sys.platform == 'win32' and ctypes.sizeof(ctypes.c_void_p) == 8,
                'runtime_available': bool(runtime), 'runtime_path': runtime or '',
                'runtime_version': version, 'runtime_major': major,
                'install_url': INSTALL_URL, 'enabled': self.enabled, 'error': self.error,
                'name': self.name, 'fps': self.fps, 'frames': self.sent}

    def configure(self, enabled, name='Sakura', fps=30):
        if type(enabled) is not bool:
            raise ValueError('enabled must be true or false.')
        with self.lock:
            if not enabled:
                self.stop()
                return {**self.status(), 'token': ''}
            if (not isinstance(name, str) or not name.strip() or len(name) > 64
                    or any(ord(c) < 32 or c in '\\/:*?"<>|' for c in name)):
                raise ValueError('Enter a sender name of 1–64 characters without reserved filename characters.')
            if type(fps) is not int or not 1 <= fps <= 60:
                raise ValueError('NDI frame rate must be an integer between 1 and 60.')
            runtime = find_runtime()
            if not runtime:
                self.error = 'Install the NDI 6 runtime from '+INSTALL_URL+' to enable NDI output.'
                raise ValueError(self.error)
            self.stop()
            self.name = name.strip()
            self.fps = fps
            self.error = ''
            self.sent = 0
            self.token = secrets.token_urlsafe(24)
            self.stop_event = threading.Event()
            self.ready = threading.Event()
            self.last_frame = time.monotonic()
            self.worker = threading.Thread(target=self._run, args=(runtime,), daemon=True,
                                           name='sakura-ndi')
            self.worker.start()
            if not self.ready.wait(5):
                self.stop()
                raise ValueError('NDI initialization timed out.')
            if self.error:
                raise ValueError(self.error)
            return {**self.status(), 'token': self.token}

    def _run(self, runtime):
        sender = None
        try:
            sender = NativeSender(runtime, self.name, self.fps)
            if self.stop_event.is_set():
                return
            self.enabled = True
            self.ready.set()
            while not self.stop_event.is_set():
                try:
                    pixels, width, height = self.frames.get(timeout=.25)
                except queue.Empty:
                    if time.monotonic()-self.last_frame > 15:
                        self.error = 'NDI output stopped because the capture client disconnected.'
                        break
                    continue
                sender.send(pixels, width, height)
                self.sent += 1
        except Exception as error:
            self.error = 'NDI output failed. '+str(error)
        finally:
            try:
                if sender:
                    sender.close()
            finally:
                self.enabled = False
                self.token = ''
                self.ready.set()

    def submit(self, token, pixels, width, height):
        with self.lock:
            if (not self.enabled or not isinstance(token, str)
                    or not secrets.compare_digest(token.encode('utf-8'), self.token.encode('utf-8'))):
                raise ValueError('NDI session is inactive. Enable output again.')
            if (type(width) is not int or type(height) is not int or width % 2
                    or not 2 <= width <= 2560 or not 1 <= height <= 2560
                    or len(pixels) != width*height*4):
                raise ValueError('Invalid RGBA frame. Use an even width up to 2560 and height up to 2560.')
            self.last_frame = time.monotonic()
            try:
                self.frames.get_nowait()
            except queue.Empty:
                pass
            self.frames.put_nowait((pixels, width, height))

    def stop(self):
        with self.lock:
            self.stop_event.set()
            self.token = ''
            self.enabled = False
            if self.worker and self.worker.is_alive():
                self.worker.join(5)
                if self.worker.is_alive():
                    raise ValueError('NDI is still stopping. Try again shortly.')
            self.worker = None
            while True:
                try:
                    self.frames.get_nowait()
                except queue.Empty:
                    break


output = NDIOutput()
