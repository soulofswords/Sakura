"""Windows DPAPI or macOS Keychain storage for the Gemini API key."""
import ctypes
import os
import sys
import json
import hashlib
import threading
from ctypes import wintypes
from pathlib import Path

from config import BASE_DIR


def _secret_dir():
    """Saved sign-ins live beside the user, not inside the install folder.

    An uninstall or reinstall replaces the program directory, which used to take every
    saved sign-in with it, so an update looked like the app had forgotten the account.
    DPAPI is bound to the Windows user rather than to a path, so moving the file keeps it
    readable. macOS stores these in Keychain and never used these files.
    """
    if sys.platform == 'darwin':
        return BASE_DIR
    base = os.environ.get('LOCALAPPDATA') or os.environ.get('XDG_CONFIG_HOME')
    if not base:
        base = os.path.join(os.path.expanduser('~'), '.local', 'share')
    return (Path(base) / 'Sakura' / 'secrets').resolve()


SECRET_DIR = _secret_dir()
KEY_FILE = SECRET_DIR / ".gemini-key.bin"
CLOUD_KEY_FILE = SECRET_DIR / '.cloud-keys.bin'
_cloud_lock = threading.RLock()
_prepared = False


def _prepare():
    """Create the secret folder once, adopting any key file left in the install folder."""
    global _prepared
    if _prepared or SECRET_DIR == BASE_DIR:
        return
    with _cloud_lock:
        if _prepared:
            return
        try:
            SECRET_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            return
        _prepared = True
        for old, new in ((BASE_DIR / '.gemini-key.bin', KEY_FILE),
                         (BASE_DIR / '.cloud-keys.bin', CLOUD_KEY_FILE)):
            try:
                if new.exists() or not old.exists():
                    continue
                # Copy first, then replace, so a crash mid-move never leaves the user with
                # no key at all. The source is removed only after the new file is complete.
                temporary = new.with_suffix('.moving')
                temporary.write_bytes(old.read_bytes())
                temporary.replace(new)
                old.unlink(missing_ok=True)
            except OSError:
                continue


def _store_encrypted(target, encrypted):
    import tempfile
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(encrypted)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def _cloud_slot(provider,endpoint=''):
    return provider+(':'+hashlib.sha256(endpoint.rstrip('/').encode()).hexdigest() if provider=='compatible' else '')

def get_cloud_key(provider,endpoint=''):
    slot=_cloud_slot(provider,endpoint)
    if sys.platform=='darwin':return _mac_keyring().get_password('Sakura Companion',slot) or ''
    _prepare()
    with _cloud_lock:
        if not CLOUD_KEY_FILE.exists():return ''
        return json.loads(_crypt(CLOUD_KEY_FILE.read_bytes(),decrypt=True).decode('utf-8')).get(slot,'')

def set_cloud_key(provider,key,endpoint=''):
    slot=_cloud_slot(provider,endpoint)
    if sys.platform=='darwin':
        store=_mac_keyring()
        if key:store.set_password('Sakura Companion',slot,key)
        elif store.get_password('Sakura Companion',slot):store.delete_password('Sakura Companion',slot)
        return
    _prepare()
    with _cloud_lock:
        data=json.loads(_crypt(CLOUD_KEY_FILE.read_bytes(),decrypt=True).decode('utf-8')) if CLOUD_KEY_FILE.exists() else {}
        if key:data[slot]=key
        else:data.pop(slot,None)
        _store_encrypted(CLOUD_KEY_FILE, _crypt(json.dumps(data).encode('utf-8')))

def _mac_keyring():
    # Explicit Apple Keychain backend, never a plaintext fallback backend.
    from keyring.backends.macOS import Keyring
    return Keyring()


def saved_cloud_keys(gemini=''):
    """Every chat-provider key the user has saved, as (provider, key) pairs, Gemini first.

    'compatible' is left out: its slot is a one-way hash of the endpoint URL, so the address
    to send the request to cannot be recovered from storage. Non-chat slots (brave, telegram,
    agent_*) are never returned, so a fallback cannot spend a key on the wrong service.
    """
    from cloud_api import PROVIDERS
    found=[]
    for provider in ['gemini',*(p for p in PROVIDERS if p!='compatible')]:
        try:
            key=(gemini or get_gemini_key()) if provider=='gemini' else get_cloud_key(provider)
        except OSError:
            continue
        if key:found.append((provider,key))
    return found

class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

def _crypt(data, decrypt=False):
    buffer = ctypes.create_string_buffer(data)
    incoming = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    outgoing = Blob()
    crypto = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypto.CryptUnprotectData if decrypt else crypto.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob),
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
        raise OSError("Windows could not protect or read the saved Gemini key.")
    try:
        return ctypes.string_at(outgoing.data, outgoing.size)
    finally:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        kernel.LocalFree(ctypes.cast(outgoing.data, ctypes.c_void_p))

def get_gemini_key():
    if sys.platform == 'darwin':
        try:
            return _mac_keyring().get_password('Sakura Companion', 'gemini-api-key') or ''
        except Exception as exc:
            raise OSError('macOS Keychain could not read the Gemini key.') from exc
    _prepare()
    if not KEY_FILE.exists(): return ""
    return _crypt(KEY_FILE.read_bytes(), decrypt=True).decode("utf-8")

def set_gemini_key(key):
    if sys.platform == 'darwin':
        try:
            keyring = _mac_keyring()
            if key:
                keyring.set_password('Sakura Companion', 'gemini-api-key', key)
            elif keyring.get_password('Sakura Companion', 'gemini-api-key') is not None:
                keyring.delete_password('Sakura Companion', 'gemini-api-key')
        except Exception as exc:
            raise OSError('macOS Keychain could not save or remove the Gemini key.') from exc
        return
    _prepare()
    if not key:
        KEY_FILE.unlink(missing_ok=True)
        return
    _store_encrypted(KEY_FILE, _crypt(key.encode("utf-8")))
