"""Read one window as pixels. The desktop is never captured, and nothing here touches disk."""
import ctypes
import io
import sys
from ctypes import wintypes

OCR_MAX_EDGE = 2560

if sys.platform == 'win32':
    _user32 = ctypes.WinDLL('user32', use_last_error=True)
    _gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowDC.argtypes = [wintypes.HWND]
    _user32.GetWindowDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
else:
    _user32 = _gdi32 = None


def _require_windows():
    if _user32 is None:
        raise RuntimeError('Window reading is Windows only.')


def foreground_handle(own=0):
    """The focused window, or 0 when it is Sakura itself."""
    _require_windows()
    handle = int(_user32.GetForegroundWindow() or 0)
    return 0 if own and handle == int(own) else handle


def _title(handle):
    length = _user32.GetWindowTextLengthW(wintypes.HWND(handle))
    buffer = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(wintypes.HWND(handle), buffer, length + 1)
    return buffer.value


def _window_class(handle):
    buffer = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(wintypes.HWND(handle), buffer, 256)
    return buffer.value


def _client_box(handle):
    """Client area as (x, y, width, height) in window coordinates."""
    rect = wintypes.RECT()
    if not _user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(rect)):
        raise OSError('The window is gone.')
    client = wintypes.RECT()
    point = wintypes.POINT()
    if (not _user32.GetClientRect(wintypes.HWND(handle), ctypes.byref(client))
            or not _user32.ClientToScreen(wintypes.HWND(handle), ctypes.byref(point))):
        raise OSError('The reader client area is unavailable.')
    return point.x - rect.left, point.y - rect.top, client.right, client.bottom


def describe(handle):
    """What the reader is pointed at, for showing on the button."""
    _require_windows()
    if not handle or not _user32.IsWindow(wintypes.HWND(handle)):
        return {'title': '', 'width': 0, 'height': 0}
    try:
        _, _, width, height = _client_box(handle)
    except OSError:
        return {'title': '', 'width': 0, 'height': 0}
    return {'title': _title(handle)[:120], 'width': width, 'height': height}


def list_windows(own_pid=0, limit=60):
    """Windows you could point the reader at, the way a share picker lists them."""
    _require_windows()
    found = []
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(handle, _):
        if not _user32.IsWindowVisible(wintypes.HWND(handle)):
            return True
        if _window_class(handle) == 'UnityWndClass':  # Sakura itself
            return True
        title = _title(handle).strip()
        if not title or _user32.IsIconic(wintypes.HWND(handle)):
            return True
        if _user32.GetWindow(wintypes.HWND(handle), 4):  # GW_OWNER: skip tool windows and dialogs
            return True
        exstyle = _user32.GetWindowLongW(wintypes.HWND(handle), -20)  # GWL_EXSTYLE
        if exstyle & 0x08000000 or exstyle & 0x00000080:  # overlays and tool windows
            return True
        if _window_class(handle) in ('Progman', 'WorkerW', 'Shell_TrayWnd', 'Windows.UI.Core.CoreWindow'):
            return True
        if own_pid:
            owner = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(owner))
            if owner.value == int(own_pid):
                return True
        try:
            _, _, width, height = _client_box(handle)
        except OSError:
            return True
        if width < 200 or height < 150:
            return True
        found.append({'handle': int(handle), 'title': title[:120], 'width': width, 'height': height})
        return len(found) < limit

    _user32.EnumWindows(callback(visit), 0)
    return {'windows': found}


def screen_box(handle):
    """Client area in screen coordinates, for placing an overlay exactly over the window."""
    _require_windows()
    if not handle or not _user32.IsWindow(wintypes.HWND(handle)):
        raise OSError('The window is gone.')
    if _user32.IsIconic(wintypes.HWND(handle)) or not _user32.IsWindowVisible(wintypes.HWND(handle)):
        raise OSError('The window is hidden.')
    rect = wintypes.RECT()
    if not _user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(rect)):
        raise OSError('The window is gone.')
    left, top, width, height = _client_box(handle)
    return rect.left + left, rect.top + top, width, height


def capture(handle, max_edge=OCR_MAX_EDGE, *, as_image=False):
    """PNG bytes (or a PIL image for local comparisons) of the client area, or b'' when the window cannot be read."""
    _require_windows()
    from PIL import Image
    if not handle or not _user32.IsWindow(wintypes.HWND(handle)):
        return b''
    if _user32.IsIconic(wintypes.HWND(handle)):
        return b''
    rect = wintypes.RECT()
    if not _user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(rect)):
        return b''
    full_w, full_h = rect.right - rect.left, rect.bottom - rect.top
    left, top, width, height = _client_box(handle)
    if width < 32 or height < 32:
        return b''
    window_dc = _user32.GetWindowDC(wintypes.HWND(handle))
    if not window_dc:
        return b''
    memory_dc = _gdi32.CreateCompatibleDC(wintypes.HDC(window_dc))
    bitmap = _gdi32.CreateCompatibleBitmap(wintypes.HDC(window_dc), full_w, full_h)
    previous = _gdi32.SelectObject(wintypes.HDC(memory_dc), wintypes.HGDIOBJ(bitmap))
    try:
        # PW_RENDERFULLCONTENT reads GPU-composited windows (browsers, Chromium apps).
        if not _user32.PrintWindow(wintypes.HWND(handle), wintypes.HDC(memory_dc), 2):
            return b''
        image = _read_bitmap(memory_dc, bitmap, full_w, full_h)
    finally:
        _gdi32.SelectObject(wintypes.HDC(memory_dc), previous)
        _gdi32.DeleteObject(wintypes.HGDIOBJ(bitmap))
        _gdi32.DeleteDC(wintypes.HDC(memory_dc))
        _user32.ReleaseDC(wintypes.HWND(handle), wintypes.HDC(window_dc))
    if image is None:
        return b''
    image = image.crop((left, top, left + width, top + height))
    if not image.getbbox():
        return b''
    if max(image.size) > max_edge:
        image.thumbnail((max_edge, max_edge), Image.LANCZOS)
    if as_image:
        return image.convert('RGB')
    output = io.BytesIO()
    image.convert('RGB').save(output, format='PNG')
    return output.getvalue()


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG), ('biHeight', wintypes.LONG),
                ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD),
                ('biCompression', wintypes.DWORD), ('biSizeImage', wintypes.DWORD),
                ('biXPelsPerMeter', wintypes.LONG), ('biYPelsPerMeter', wintypes.LONG),
                ('biClrUsed', wintypes.DWORD), ('biClrImportant', wintypes.DWORD)]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [('bmiHeader', _BITMAPINFOHEADER), ('bmiColors', wintypes.DWORD * 3)]


def _read_bitmap(memory_dc, bitmap, width, height):
    from PIL import Image
    info = _BITMAPINFO()
    info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    info.bmiHeader.biWidth = width
    info.bmiHeader.biHeight = -height  # top-down rows
    info.bmiHeader.biPlanes = 1
    info.bmiHeader.biBitCount = 32
    buffer = ctypes.create_string_buffer(width * height * 4)
    if not _gdi32.GetDIBits(wintypes.HDC(memory_dc), wintypes.HBITMAP(bitmap), 0, height,
                            buffer, ctypes.byref(info), 0):
        return None
    return Image.frombuffer('RGBA', (width, height), buffer, 'raw', 'BGRA', 0, 1).convert('RGB')


def frame_hash(data):
    """Cheap change signal for the scroll watcher. Eight bytes is enough to spot a new page."""
    import hashlib
    return hashlib.blake2b(data, digest_size=8).hexdigest() if data else ''
