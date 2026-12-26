"""Click-through on-screen annotations and action feedback for Sakura computer use.

The overlay is purely visual: it never takes focus or clicks, writes no files, and stays out of
screen captures so it can never feed back into the agent's own screenshots. Windows and macOS.
"""
import io
import math
import os
import re
import subprocess
import sys
import threading
import time

from PIL import Image, ImageChops, ImageDraw, ImageFont

_IS_WINDOWS = sys.platform == 'win32'
_IS_MAC = sys.platform == 'darwin'

if _IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL('user32', use_last_error=True)
    _gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
    _kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    _user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = ctypes.c_ssize_t
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.RegisterClassW.argtypes = [ctypes.c_void_p]
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                            ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
                                            ctypes.POINTER(wintypes.POINT), wintypes.DWORD,
                                            ctypes.c_void_p, wintypes.DWORD]
    _user32.UpdateLayeredWindow.restype = wintypes.BOOL
    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    _user32.DefWindowProcW.restype = ctypes.c_ssize_t
    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    _gdi32.CreateDIBSection.restype = wintypes.HANDLE
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]

    WDA_EXCLUDEFROMCAPTURE = 0x11
    WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x8000000
    WS_EX_TOPMOST, WS_POPUP = 0x8, 0x80000000
    ULW_ALPHA, AC_SRC_ALPHA, AC_SRC_OVER = 0x02, 0x01, 0x00

    class _BLENDFUNCTION(ctypes.Structure):
        _fields_ = [('BlendOp', ctypes.c_byte), ('BlendFlags', ctypes.c_byte),
                    ('SourceConstantAlpha', ctypes.c_byte), ('AlphaFormat', ctypes.c_byte)]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [('biSize', wintypes.DWORD), ('biWidth', wintypes.LONG), ('biHeight', wintypes.LONG),
                    ('biPlanes', wintypes.WORD), ('biBitCount', wintypes.WORD),
                    ('biCompression', wintypes.DWORD), ('biSizeImage', wintypes.DWORD),
                    ('biXPelsPerMeter', wintypes.LONG), ('biYPelsPerMeter', wintypes.LONG),
                    ('biClrUsed', wintypes.DWORD), ('biClrImportant', wintypes.DWORD)]

    class _BITMAPINFO(ctypes.Structure):
        _fields_ = [('bmiHeader', _BITMAPINFOHEADER), ('bmiColors', wintypes.DWORD * 3)]

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [('style', wintypes.UINT), ('lpfnWndProc', ctypes.c_void_p),
                    ('cbClsExtra', ctypes.c_int), ('cbWndExtra', ctypes.c_int),
                    ('hInstance', wintypes.HINSTANCE), ('hIcon', wintypes.HICON),
                    ('hCursor', wintypes.HANDLE), ('hbrBackground', wintypes.HBRUSH),
                    ('lpszMenuName', wintypes.LPCWSTR), ('lpszClassName', wintypes.LPCWSTR)]

    _WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                  ctypes.c_size_t, ctypes.c_ssize_t)

COLORS = {
    'pink': (255, 111, 179),
    'cyan': (92, 225, 230),
    'yellow': (255, 209, 102),
    'green': (125, 232, 160),
    'red': (255, 95, 109),
    'white': (255, 255, 255),
}
KINDS = ('box', 'ellipse', 'arrow', 'pointer', 'text')
MAX_SHAPES = 12
FONTS_BOLD = ('segoeuib.ttf', 'arialbd.ttf', 'segoeui.ttf', 'arial.ttf')
FONTS_PLAIN = ('segoeui.ttf', 'arial.ttf')


def _mac_overlay_ready():
    import importlib.util
    try:
        return importlib.util.find_spec('AppKit') is not None and importlib.util.find_spec('Quartz') is not None
    except (ImportError, ValueError):
        return False


def available():
    if _IS_WINDOWS:
        return True
    return _IS_MAC and _mac_overlay_ready()


def _appkit_frame(x, y, width, height, main_height):
    """Quartz top-left global points -> AppKit bottom-left global points."""
    return (int(x), int(round(main_height - (int(y) + int(height)))), int(width), int(height))


def _font(size, bold=True):
    for name in FONTS_BOLD if bold else FONTS_PLAIN:
        path = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', name)
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                break
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def _coordinate(value, name, minimum, maximum, index):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f'Annotation {index}: {name} must be a whole number.')
    if not (minimum <= value <= maximum):
        raise ValueError(f'Annotation {index}: {name} must be between {minimum} and {maximum}.')
    return value


def _shape_bounds(screen):
    if not screen:
        return None
    if isinstance(screen, dict):
        screen = [screen]
    if isinstance(screen, (list, tuple)) and len(screen) == 2 and \
            all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in screen):
        width, height = int(screen[0]), int(screen[1])
        return (0, 0, width, height) if width > 0 and height > 0 else None
    if isinstance(screen, (list, tuple)):
        rows = [row for row in screen if isinstance(row, dict) and 'x' in row and 'width' in row]
        if rows:
            left = min(int(row['x']) for row in rows)
            top = min(int(row['y']) for row in rows)
            right = max(int(row['x']) + int(row['width']) for row in rows)
            bottom = max(int(row['y']) + int(row['height']) for row in rows)
            return left, top, right, bottom
    return None


def normalize_shapes(shapes, screen):
    """Validate and reduce requested shapes to the fields the painter actually reads."""
    if not isinstance(shapes, list) or not shapes:
        raise ValueError('Add at least one annotation shape.')
    if len(shapes) > MAX_SHAPES:
        raise ValueError(f'Propose at most {MAX_SHAPES} annotation shapes at once.')
    bounds = _shape_bounds(screen)
    left, top, right, bottom = bounds if bounds else (-20000, -20000, 20000, 20000)

    def inside(x, y):
        return not bounds or (left <= x < right and top <= y < bottom)

    normalized = []
    for index, raw in enumerate(shapes, 1):
        if not isinstance(raw, dict):
            raise ValueError(f'Annotation {index} must be an object.')
        kind = str(raw.get('type') or '').strip().lower()
        if kind not in KINDS:
            raise ValueError(f'Annotation {index}: type must be one of {", ".join(KINDS)}.')
        x = _coordinate(raw.get('x'), 'x', -20000, 20000, index)
        y = _coordinate(raw.get('y'), 'y', -20000, 20000, index)
        if not inside(x, y):
            raise ValueError(f'Annotation {index}: x, y is outside this screen layout.')
        color = str(raw.get('color') or 'pink').strip().lower()
        if color not in COLORS:
            raise ValueError(f'Annotation {index}: color must be one of {", ".join(COLORS)}.')
        label = re.sub(r'\s+', ' ', str(raw.get('label') or '')).strip()
        if len(label) > 200:
            raise ValueError(f'Annotation {index}: label is longer than 200 characters.')
        shape = {'type': kind, 'x': x, 'y': y, 'color': color}
        if kind in ('box', 'ellipse'):
            width = _coordinate(raw.get('width'), 'width', 2, 20000, index)
            height = _coordinate(raw.get('height'), 'height', 2, 20000, index)
            if bounds and (x + width > right or y + height > bottom):
                raise ValueError(f'Annotation {index}: {kind} extends outside this screen layout.')
            shape.update(width=width, height=height)
        elif kind == 'arrow':
            to_x = _coordinate(raw.get('to_x'), 'to_x', -20000, 20000, index)
            to_y = _coordinate(raw.get('to_y'), 'to_y', -20000, 20000, index)
            if not inside(to_x, to_y):
                raise ValueError(f'Annotation {index}: arrow endpoint is outside this screen layout.')
            if to_x == x and to_y == y:
                raise ValueError(f'Annotation {index}: arrow start and end are the same point.')
            shape.update(to_x=to_x, to_y=to_y)
        elif kind == 'pointer':
            radius = raw.get('radius', 28)
            shape['radius'] = _coordinate(radius, 'radius', 4, 120, index)
        elif kind == 'text' and not label:
            raise ValueError(f'Annotation {index}: a text annotation needs a label.')
        if label:
            shape['label'] = label
        normalized.append(shape)
    return normalized


def _plate_size(draw, text, font):
    box = draw.textbbox((0, 0), text, font=font)
    return max(24, box[2] - box[0] + 16), max(20, box[3] - box[1] + 10), box[0], box[1]


def _draw_label(draw, size, text, x, y, color, font):
    plate_w, plate_h, offset_x, offset_y = _plate_size(draw, text, font)
    max_x = max(2, size[0] - plate_w - 2)
    max_y = max(2, size[1] - plate_h - 2)
    px = max(2, min(max_x, int(x)))
    py = max(2, min(max_y, int(y)))
    draw.rounded_rectangle((px, py, px + plate_w, py + plate_h), radius=7,
                           fill=(12, 10, 22, 232), outline=color + (255,), width=2)
    draw.text((px + 8 - offset_x, py + 5 - offset_y), text, font=font, fill=(255, 255, 255, 255))


def render_annotations(shapes, width, height, origin=(0, 0)):
    """Pure renderer used for both live painting and tests; origin is the top-left screen point."""
    size = (max(1, int(width)), max(1, int(height)))
    image = Image.new('RGBA', size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    origin_x, origin_y = int(origin[0]), int(origin[1])
    label_font = _font(15, bold=True)
    text_font = _font(18, bold=True)
    for shape in shapes or []:
        color = COLORS.get(shape.get('color'), COLORS['pink'])
        kind = shape.get('type')
        absolute_x, absolute_y = int(shape.get('x', 0)), int(shape.get('y', 0))
        x, y = absolute_x - origin_x, absolute_y - origin_y
        label = str(shape.get('label') or '')
        if kind == 'box':
            w, h = max(2, int(shape.get('width', 2))), max(2, int(shape.get('height', 2)))
            draw.rounded_rectangle((x, y, x + w - 1, y + h - 1), radius=10,
                                   fill=color + (34,), outline=color + (255,), width=4)
            if label:
                _, plate_h, _, _ = _plate_size(draw, label, label_font)
                top = y - plate_h - 6
                _draw_label(draw, size, label, x, top if top >= 2 else y + 6, color, label_font)
        elif kind == 'ellipse':
            w, h = max(2, int(shape.get('width', 2))), max(2, int(shape.get('height', 2)))
            draw.ellipse((x, y, x + w - 1, y + h - 1), fill=color + (30,), outline=color + (255,), width=4)
            if label:
                _, plate_h, _, _ = _plate_size(draw, label, label_font)
                top = y + h + 6
                if top + plate_h > size[1] - 2:
                    top = y - plate_h - 6
                _draw_label(draw, size, label, x, max(2, top), color, label_font)
        elif kind == 'arrow':
            to_x = int(shape.get('to_x', absolute_x)) - origin_x
            to_y = int(shape.get('to_y', absolute_y)) - origin_y
            draw.line((x, y, to_x, to_y), fill=color + (235,), width=5)
            angle = math.atan2(to_y - y, to_x - x)
            head = 18
            left = (to_x - head * math.cos(angle - 0.45), to_y - head * math.sin(angle - 0.45))
            right = (to_x - head * math.cos(angle + 0.45), to_y - head * math.sin(angle + 0.45))
            draw.polygon([(to_x, to_y), left, right], fill=color + (255,))
            draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill=color + (255,))
            if label:
                mid_x = x + (to_x - x) * 0.5 + 10
                mid_y = y + (to_y - y) * 0.5 - 36
                _draw_label(draw, size, label, mid_x, mid_y, color, label_font)
        elif kind == 'pointer':
            radius = max(4, int(shape.get('radius', 28)))
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color + (28,), outline=color + (255,), width=5)
            inner = max(4, int(radius * 0.5))
            draw.ellipse((x - inner, y - inner, x + inner, y + inner), outline=color + (180,), width=2)
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=(255, 255, 255, 255))
            if label:
                _draw_label(draw, size, label, x + radius + 8, y - radius, color, label_font)
        elif kind == 'text' and label:
            _draw_label(draw, size, label, x, y, color, text_font)
    return image


def _premultiplied(image):
    """UpdateLayeredWindow wants premultiplied BGRA, not straight-alpha RGBA."""
    red, green, blue, alpha = image.split()
    return Image.merge('RGBA', (ImageChops.multiply(red, alpha), ImageChops.multiply(green, alpha),
                                ImageChops.multiply(blue, alpha), alpha)).tobytes('raw', 'BGRA')


class AnnotationOverlay:
    """Topmost click-through full-primary-screen overlay with separate annotation and feedback layers."""

    def __init__(self):
        self.hwnd = 0
        self.painted = 0
        self.error = ''
        self.last_error = 0
        self._mac_process = None
        self._lock = threading.RLock()
        self._shapes = []
        self._shape_expiry = 0.0
        self._feedback = []
        self._feedback_expiry = 0.0
        self._dirty = True
        self._running = False
        self._visible = False
        self._geometry = None
        self._thread = None
        self._proc = _WNDPROC(self._on_message) if _IS_WINDOWS else None

    def _on_message(self, hwnd, message, wparam, lparam):
        return _user32.DefWindowProcW(wintypes.HWND(hwnd), message, wparam, lparam)

    def _create(self):
        if not _IS_WINDOWS:
            raise OSError('This overlay window path is for Windows only.')
        hinstance = _kernel32.GetModuleHandleW(None)
        name = f'SakuraComputerOverlay{os.getpid()}'
        klass = _WNDCLASSW()
        klass.lpfnWndProc = ctypes.cast(self._proc, ctypes.c_void_p)
        klass.hInstance = hinstance
        klass.lpszClassName = name
        _user32.RegisterClassW(ctypes.byref(klass))
        style = WS_POPUP
        ex = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
        self.hwnd = _user32.CreateWindowExW(ex, name, 'Sakura computer overlay', style,
                                            0, 0, 10, 10, None, None, hinstance, None)
        if not self.hwnd:
            raise OSError('Could not create the computer-use overlay window.')
        # Always exclude from capture, even if the caption overlay's debug override is set:
        # annotations must never feed back into the agent's own screenshots.
        _user32.SetWindowDisplayAffinity(wintypes.HWND(self.hwnd), WDA_EXCLUDEFROMCAPTURE)
        return self.hwnd

    def _paint(self, image, origin=(0, 0)):
        width, height = image.size
        screen = _user32.GetDC(None)
        memory = _gdi32.CreateCompatibleDC(wintypes.HDC(screen))
        info = _BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        bitmap = _gdi32.CreateDIBSection(wintypes.HDC(memory), ctypes.byref(info), 0,
                                         ctypes.byref(bits), None, 0)
        if not bitmap:
            _gdi32.DeleteDC(wintypes.HDC(memory))
            _user32.ReleaseDC(None, wintypes.HDC(screen))
            return False
        data = _premultiplied(image)
        ctypes.memmove(bits, data, len(data))
        previous = _gdi32.SelectObject(wintypes.HDC(memory), wintypes.HGDIOBJ(bitmap))
        blend = _BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        size = wintypes.SIZE(width, height)
        source = wintypes.POINT(0, 0)
        destination = wintypes.POINT(int(origin[0]), int(origin[1]))
        ok = _user32.UpdateLayeredWindow(wintypes.HWND(self.hwnd), wintypes.HDC(screen),
                                         ctypes.byref(destination), ctypes.byref(size),
                                         wintypes.HDC(memory), ctypes.byref(source), 0,
                                         ctypes.byref(blend), ULW_ALPHA)
        if ok:
            self.painted += 1
        else:
            self.last_error = ctypes.get_last_error()
        _gdi32.SelectObject(wintypes.HDC(memory), previous)
        _gdi32.DeleteObject(wintypes.HGDIOBJ(bitmap))
        _gdi32.DeleteDC(wintypes.HDC(memory))
        _user32.ReleaseDC(None, wintypes.HDC(screen))
        return bool(ok)

    def _ensure_thread(self):
        if not available():
            raise OSError('On-screen annotations are not available on this computer.')
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._running = True
            self._thread = threading.Thread(target=self._loop, name='SakuraComputerOverlay', daemon=True)
            self._thread.start()

    def show(self, shapes, seconds=20):
        if not available():
            raise OSError('On-screen annotations are not available on this computer.')
        with self._lock:
            self._shapes = [dict(shape) for shape in shapes]
            self._shape_expiry = time.monotonic() + max(0.5, float(seconds))
            self._dirty = True
        self._ensure_thread()
        return len(self._shapes)

    def feedback(self, shapes, seconds=1.0):
        if not available():
            return
        with self._lock:
            self._feedback = [dict(shape) for shape in shapes]
            self._feedback_expiry = time.monotonic() + max(0.2, float(seconds))
            self._dirty = True
        try:
            self._ensure_thread()
        except OSError:
            pass

    def clear(self, feedback=True):
        with self._lock:
            self._shapes = []
            self._shape_expiry = 0.0
            if feedback:
                self._feedback = []
                self._feedback_expiry = 0.0
            self._dirty = True

    @property
    def visible(self):
        return self._visible

    def _stop_mac_process(self):
        process = self._mac_process
        self._mac_process = None
        if process is None:
            return
        try:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
        except OSError:
            pass
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=0.5)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass

    def _start_mac_process(self, png_bytes, left, top, width, height, ttl):
        self._stop_mac_process()
        try:
            process = subprocess.Popen(
                [sys.executable, __file__, '--mac-overlay', str(int(left)), str(int(top)),
                 str(int(width)), str(int(height)), f'{float(ttl):.3f}'],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            self.error = f'{exc.__class__.__name__}: {exc}'
            return False
        try:
            process.stdin.write(png_bytes)
            process.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        self._mac_process = process
        self.painted += 1
        return True

    def _mac_loop(self):
        try:
            while self._running:
                try:
                    self._mac_step()
                except Exception as exc:
                    self.error = f'{exc.__class__.__name__}: {exc}'
                    time.sleep(0.2)
                time.sleep(0.033)
        finally:
            self._stop_mac_process()
            self._visible = False

    def _mac_step(self):
        now = time.monotonic()
        with self._lock:
            changed_expiry = False
            if self._shapes and self._shape_expiry <= now:
                self._shapes = []
                self._shape_expiry = 0.0
                changed_expiry = True
            if self._feedback and self._feedback_expiry <= now:
                self._feedback = []
                self._feedback_expiry = 0.0
                changed_expiry = True
            dirty = self._dirty or changed_expiry
            self._dirty = False
            shapes = list(self._shapes) + list(self._feedback)
            expiries = []
            if self._shapes:
                expiries.append(self._shape_expiry)
            if self._feedback:
                expiries.append(self._feedback_expiry)
        if not shapes:
            if self._mac_process is not None or self._visible:
                self._stop_mac_process()
                self._visible = False
            return
        import macos_support
        layout = macos_support.displays()
        left, top, width, height = macos_support.combined_bounds(layout)
        if width < 40 or height < 40:
            return
        running = self._mac_process is not None and self._mac_process.poll() is None
        if not dirty and self._visible and running:
            return
        image = render_annotations(shapes, width, height, origin=(left, top))
        buffer = io.BytesIO()
        image.save(buffer, format='PNG')
        ttl = max(0.2, min(expiries) - now) if expiries else 1.0
        if self._start_mac_process(buffer.getvalue(), left, top, width, height, ttl):
            self._visible = True

    def _loop(self):
        if _IS_MAC:
            self._mac_loop()
            return
        if not _IS_WINDOWS:
            self._running = False
            return
        try:
            self._create()
        except Exception as exc:
            self.error = f'{exc.__class__.__name__}: {exc}'
            self._running = False
            return
        message = wintypes.MSG()
        while self._running:
            while _user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                _user32.DispatchMessageW(ctypes.byref(message))
            try:
                self._step()
            except Exception as exc:
                self.error = f'{exc.__class__.__name__}: {exc}'
                time.sleep(0.2)
        if self.hwnd:
            _user32.DestroyWindow(wintypes.HWND(self.hwnd))
            self.hwnd = 0
        self._visible = False

    def _step(self):
        if not self.hwnd:
            return
        now = time.monotonic()
        with self._lock:
            changed_expiry = False
            if self._shapes and self._shape_expiry <= now:
                self._shapes = []
                self._shape_expiry = 0.0
                changed_expiry = True
            if self._feedback and self._feedback_expiry <= now:
                self._feedback = []
                self._feedback_expiry = 0.0
                changed_expiry = True
            dirty = self._dirty or changed_expiry
            self._dirty = False
            shapes = list(self._shapes) + list(self._feedback)
        if not shapes:
            if self._visible:
                _user32.ShowWindow(wintypes.HWND(self.hwnd), 0)
                self._visible = False
                self._geometry = None
            time.sleep(0.033)
            return
        left, top = _user32.GetSystemMetrics(76), _user32.GetSystemMetrics(77)
        width, height = _user32.GetSystemMetrics(78), _user32.GetSystemMetrics(79)
        if width <= 0 or height <= 0:
            left, top = 0, 0
            width, height = _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1)
        if width < 40 or height < 40:
            time.sleep(0.033)
            return
        geometry = (left, top, width, height)
        if not dirty and self._visible and geometry == self._geometry:
            time.sleep(0.033)
            return
        image = render_annotations(shapes, width, height, origin=(left, top))
        if self._paint(image, origin=(left, top)):
            self._geometry = geometry
            if not self._visible:
                _user32.ShowWindow(wintypes.HWND(self.hwnd), 4)  # SW_SHOWNOACTIVATE
                self._visible = True
        time.sleep(0.033)

    def close(self):
        self.clear()
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.5)
        self._thread = None
        self._stop_mac_process()


controller = AnnotationOverlay()


def feedback_for(tool, args):
    """Best-effort temporary visual marker for an executed pointer action."""
    if not available():
        return
    shapes = []
    seconds = 0.9
    try:
        if tool == 'computer.click':
            shapes = [{'type': 'pointer', 'x': int(args['x']), 'y': int(args['y']),
                       'color': 'pink', 'radius': 26}]
        elif tool == 'computer.drag':
            shapes = [
                {'type': 'arrow', 'x': int(args['from_x']), 'y': int(args['from_y']),
                 'to_x': int(args['to_x']), 'to_y': int(args['to_y']), 'color': 'cyan'},
                {'type': 'pointer', 'x': int(args['from_x']), 'y': int(args['from_y']),
                 'color': 'cyan', 'radius': 16},
            ]
            seconds = 1.2
        elif tool == 'computer.scroll':
            import desktop_control
            x, y = desktop_control.pointer_position()
            label = ('scroll ' + str(args.get('direction', ''))).strip()
            shapes = [{'type': 'text', 'x': x + 18, 'y': y + 18, 'color': 'yellow', 'label': label}]
            seconds = 0.8
        if shapes:
            controller.feedback(shapes, seconds)
    except Exception:
        pass


def _run_mac_overlay(arguments):
    try:
        import AppKit
        from Foundation import NSData
    except ImportError:
        return 1
    try:
        left, top, width, height = (int(arguments[index]) for index in range(4))
        ttl = max(0.2, float(arguments[4]))
    except (IndexError, ValueError):
        return 2
    data = sys.stdin.buffer.read()
    if not data:
        return 3
    try:
        screens = AppKit.NSScreen.screens()
        main_height = float(screens[0].frame().size.height)
        frame = _appkit_frame(left, top, width, height, main_height)
        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(getattr(AppKit, 'NSApplicationActivationPolicyAccessory', 1))
        app.finishLaunching()
        style = getattr(AppKit, 'NSWindowStyleMaskBorderless', 0)
        backing = getattr(AppKit, 'NSBackingStoreBuffered', 2)
        window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            AppKit.NSMakeRect(*frame), style, backing, False)
        window.setOpaque_(False)
        window.setBackgroundColor_(AppKit.NSColor.clearColor())
        window.setHasShadow_(False)
        window.setIgnoresMouseEvents_(True)
        window.setLevel_(getattr(AppKit, 'NSFloatingWindowLevel', 3))
        window.setSharingType_(0)
        behavior = (getattr(AppKit, 'NSWindowCollectionBehaviorCanJoinAllSpaces', 1) |
                    getattr(AppKit, 'NSWindowCollectionBehaviorStationary', 16) |
                    getattr(AppKit, 'NSWindowCollectionBehaviorIgnoresCycle', 64))
        window.setCollectionBehavior_(behavior)
        window.setReleasedWhenClosed_(False)
        ns_data = NSData.alloc().initWithBytes_length_(data, len(data))
        image = AppKit.NSImage.alloc().initWithData_(ns_data)
        if image is None:
            return 4
        image.setSize_(AppKit.NSMakeSize(float(width), float(height)))
        view = AppKit.NSImageView.alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, width, height))
        view.setImage_(image)
        view.setImageScaling_(getattr(AppKit, 'NSImageScaleAxesIndependently', 0))
        window.setContentView_(view)
        window.orderFrontRegardless()
        deadline = time.monotonic() + ttl
        mask = getattr(AppKit, 'NSEventMaskAny', 0xFFFFFFFF)
        mode = getattr(AppKit, 'NSDefaultRunLoopMode', 'kCFRunLoopDefaultMode')
        while time.monotonic() < deadline:
            event = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
                mask, AppKit.NSDate.dateWithTimeIntervalSinceNow_(0.05), mode, True)
            if event:
                app.sendEvent_(event)
        window.orderOut_(None)
        return 0
    except Exception:
        return 1


if __name__ == '__main__' and len(sys.argv) > 1 and sys.argv[1] == '--mac-overlay':
    raise SystemExit(_run_mac_overlay(sys.argv[2:]))
