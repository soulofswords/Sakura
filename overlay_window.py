"""Draws English on top of one window, click-through, in memory only. Nothing is written to disk."""
import ctypes
import os
import threading
import time
from ctypes import wintypes

from PIL import Image, ImageChops, ImageDraw, ImageFont

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# 64-bit safety: without these, ctypes truncates handles to 32 bits and every call fails quietly.
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE
_user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.DispatchMessageW.restype = ctypes.c_ssize_t
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.GetWindowDC.argtypes = [wintypes.HWND]
_user32.GetWindowDC.restype = wintypes.HDC
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetAncestor.restype = wintypes.HWND
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.RegisterClassW.argtypes = [ctypes.c_void_p]
_user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR,wintypes.HINSTANCE]
_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
_gdi32.CreateDIBSection.restype = wintypes.HANDLE
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                        ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
                                        ctypes.POINTER(wintypes.POINT), wintypes.DWORD,
                                        ctypes.c_void_p, wintypes.DWORD]
_user32.UpdateLayeredWindow.restype = wintypes.BOOL

WDA_EXCLUDEFROMCAPTURE = 0x11
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x8000000
WS_EX_TOPMOST, WS_POPUP = 0x8, 0x80000000
ULW_ALPHA, AC_SRC_ALPHA, AC_SRC_OVER = 0x02, 0x01, 0x00
GA_ROOT = 2


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_byte), ("BlendFlags", ctypes.c_byte),
                ("SourceConstantAlpha", ctypes.c_byte), ("AlphaFormat", ctypes.c_byte)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                              ctypes.c_size_t, ctypes.c_ssize_t)
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
_user32.DefWindowProcW.restype = ctypes.c_ssize_t

PLATE = (255, 255, 252, 255)
INK = (24, 24, 29, 255)
OUTLINE = (40, 40, 45, 65)
FONTS = ("segoeuib.ttf", "segoeui.ttf", "arialbd.ttf", "arial.ttf")


from functools import lru_cache


@lru_cache(maxsize=32)
def _font(size):
    for name in FONTS:
        path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name)
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                break
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def _wrap(draw, text, font, width):
    """Greedy wrap that also honours explicit line breaks from the page."""
    lines = []
    for paragraph in str(text).splitlines() or [""]:
        words = paragraph.split()
        if not words:
            continue
        pieces = []
        for word in words:
            if draw.textlength(word, font=font) <= width:
                pieces.append(word)
                continue
            piece = ""
            for char in word:
                if piece and draw.textlength(piece+char,font=font)>width:
                    pieces.append(piece)
                    piece = ""
                piece += char
            pieces.append(piece)
        words = pieces
        current = words[0]
        for word in words[1:]:
            candidate = current + " " + word
            if draw.textlength(candidate, font=font) <= width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines or [""]


def _fit(draw, text, width, height):
    """Largest font whose wrapped text fits, with the plate size it needs."""
    best = None
    for size in range(max(10, min(26, int(height) - 1)), 9, -1):
        font = _font(size)
        lines = _wrap(draw, text, font, max(24, width - 10))
        line_height = int(size * 1.16)
        widest = max([draw.textlength(line, font=font) for line in lines] or [0])
        best = (font, lines, line_height, widest)
        split_word = any(draw.textlength(word, font=font)>width-10 for word in text.split())
        if not split_word and len(lines) * line_height <= max(height - 8, line_height) and widest <= width - 10:
            return best
    return best


def _plate(image, x, y, width, height, lines, font):
    """A dark plate over the original lettering, with the English inside it and clipped to fit."""
    layer = Image.new("RGBA", (max(1, width), max(1, height)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle((0, 0, max(1, width) - 1, max(1, height) - 1), radius=6,
                           fill=PLATE, outline=OUTLINE, width=1)
    cursor = max(4, (height - int(font.size * 1.16) * len(lines)) // 2)
    for line in lines:
        if cursor + font.size > height - 4:
            break
        draw.text((max(5, (width - draw.textlength(line, font=font)) / 2), cursor), line, font=font, fill=INK)
        cursor += int(font.size * 1.16)
    image.alpha_composite(layer, (max(0, x), max(0, y)))


def _in_place(image, draw, row):
    x,y,w,h = map(int,row['box'])
    if w<=0 or h<=0:return
    bubble=row.get('bubble')
    pad=0 if bubble else 3
    left,top=max(0,x-pad),max(0,y-pad)
    right,bottom=min(image.width,x+w+pad),min(image.height,y+h+pad)
    if right<=left or bottom<=top:return
    w,h=right-left,bottom-top
    text=' '.join(row['english'].split())
    dark=row.get('dark',False)
    bg,fg=(INK,PLATE) if dark else ((255,255,255,255),INK)
    font,lines,step,_=_fit(draw,text,w,h)
    # Short caption boxes sometimes need a second line. Expand around their centre.
    if step*len(lines)+5>h:
        w=min(image.width,max(w,int((len(text)*72)**.5*1.7)))
        font,lines,step,_=_fit(draw,text,w,h)
        h=min(image.height,max(h,step*len(lines)+6))
        left=max(0,min(image.width-w,x+(int(row['box'][2])-w)//2))
        top=max(0,min(image.height-h,y+(int(row['box'][3])-h)//2))
    draw.rounded_rectangle((left,top,left+w-1,top+h-1),radius=3,fill=bg)
    for i,line in enumerate(lines):
        draw.text((left+w/2,top+h/2+(i-(len(lines)-1)/2)*step),line,
                  anchor="mm",font=font,fill=fg)


def render(rows, width, height):
    """The overlay pixels for one frame: a plate per translated line, or a strip when boxes are missing."""
    image = Image.new("RGBA", (max(1, width), max(1, height)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    boxed = [row for row in rows if row.get("box") and str(row.get("english") or "").strip()]
    loose = [row for row in rows if not row.get("box") and str(row.get("english") or "").strip()]
    for row in boxed:
        if 'bubble' in row:
            _in_place(image,draw,row)
            continue
        x, y, w, h = [int(value) for value in row["box"]]
        w, h = max(w, 40), max(h, 18)
        text = str(row["english"]).strip()
        w = min(max(w, 100), max(40, width - x - 4))
        font, lines, line_height, widest = _fit(draw, text, w, h)
        plate_w = int(min(max(w, widest + 12), max(48, width - x - 2)))
        plate_h = int(min(max(h + 4, len(lines) * line_height + 8), max(h + 4, int(h * 3.2))))
        _plate(image, x - 3, y - 3, plate_w, plate_h, lines, font)
    if loose:
        text = "\n".join(str(row["english"]).strip() for row in loose[:8])
        font = _font(15)
        lines = [line for paragraph in text.splitlines() for line in _wrap(draw, paragraph, font, 560)]
        plate_h = min(height - 24, len(lines) * 18 + 12)
        _plate(image, 12, height - plate_h - 12, min(width - 24, 600), plate_h, lines, font)
    return image


def _premultiplied(image):
    """UpdateLayeredWindow wants premultiplied BGRA, not straight-alpha RGBA."""
    red, green, blue, alpha = image.split()
    return Image.merge("RGBA", (ImageChops.multiply(red, alpha), ImageChops.multiply(green, alpha),
                               ImageChops.multiply(blue, alpha), alpha)).tobytes("raw", "BGRA")


class OverlayWindow:
    """A topmost, click-through, per-pixel transparent window glued over the reader window."""

    def __init__(self, target):
        self.target = int(target)
        self.hwnd = 0
        self.rows = []
        self.size = (0, 0)
        self._dirty = True
        self._lock = threading.RLock()
        self._running = False
        self._visible = False
        self._last_geometry = None
        self._thread = None
        self.painted = 0
        self.last_error = 0
        self.error = ""
        self._proc = _WNDPROC(self._on_message)

    def _on_message(self, hwnd, message, wparam, lparam):
        return _user32.DefWindowProcW(wintypes.HWND(hwnd), message, wparam, lparam)

    def _create(self):
        hinstance = _kernel32.GetModuleHandleW(None)
        name = self._class_name = f"SakuraReaderOverlay{os.getpid()}_{id(self)}"
        klass = _WNDCLASSW()
        klass.lpfnWndProc = ctypes.cast(self._proc, ctypes.c_void_p)
        klass.hInstance = hinstance
        klass.lpszClassName = name
        if not _user32.RegisterClassW(ctypes.byref(klass)):
            raise ctypes.WinError(ctypes.get_last_error())
        style = WS_POPUP
        ex = (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST)
        self.hwnd = _user32.CreateWindowExW(ex, name, "Sakura reader overlay", style,
                                           0, 0, 10, 10, None, None, hinstance, None)
        if not self.hwnd:
            _user32.UnregisterClassW(name,hinstance)
            raise OSError("Could not create the translation overlay window.")
        if not os.environ.get("SAKURA_OVERLAY_CAPTURABLE"):
            # Keep the overlay out of screenshots and recordings; it must never read its own output.
            _user32.SetWindowDisplayAffinity(wintypes.HWND(self.hwnd), WDA_EXCLUDEFROMCAPTURE)
        self.shown = True
        return self.hwnd

    def _paint(self, image, x, y):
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
            return
        data = _premultiplied(image)
        ctypes.memmove(bits, data, len(data))
        previous = _gdi32.SelectObject(wintypes.HDC(memory), wintypes.HGDIOBJ(bitmap))
        blend = _BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        size = wintypes.SIZE(width, height)
        source = wintypes.POINT(0, 0)
        destination = wintypes.POINT(int(x), int(y))
        ok = _user32.UpdateLayeredWindow(wintypes.HWND(self.hwnd), wintypes.HDC(screen),
                                         ctypes.byref(destination), ctypes.byref(size),
                                         wintypes.HDC(memory), ctypes.byref(source), 0,
                                         ctypes.byref(blend), ULW_ALPHA)
        if ok:
            self.painted += 1
            if self.rows and os.getenv("SAKURA_READER_METRICS"):
                from live_reader import _metrics
                _metrics("painted",self.painted,image.getbbox())
        else:
            self.last_error = ctypes.get_last_error()
            self.error = "Could not draw translations (Windows error %s)." % self.last_error
        _gdi32.SelectObject(wintypes.HDC(memory), previous)
        _gdi32.DeleteObject(wintypes.HGDIOBJ(bitmap))
        _gdi32.DeleteDC(wintypes.HDC(memory))
        _user32.ReleaseDC(None, wintypes.HDC(screen))

    def set_content(self, rows, size):
        with self._lock:
            self.rows = list(rows)
            self.size = (int(size[0]), int(size[1]))
            self._dirty = True

    def _geometry(self):
        import screen_reader
        try:
            return screen_reader.screen_box(self.target)
        except Exception as exc:
            self.error = f"geometry: {exc.__class__.__name__}: {exc}"
            return None

    def _loop(self):
        # The window belongs to this thread: ShowWindow from another thread waits on a
        # message loop that never runs and locks the overlay up.
        try:
            self._create()
        except Exception as exc:
            self.error = f"{exc.__class__.__name__}: {exc}"
            return
        message = wintypes.MSG()
        while self._running:
            while _user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                _user32.DispatchMessageW(ctypes.byref(message))
            try:
                self._step()
            except Exception as exc:
                self.error = f"{exc.__class__.__name__}: {exc}"
                time.sleep(0.2)
        if self.hwnd:
            _user32.DestroyWindow(wintypes.HWND(self.hwnd))
            self.hwnd = 0
            _user32.UnregisterClassW(self._class_name,_kernel32.GetModuleHandleW(None))

    def _step(self):
        time.sleep(0.033)
        if not self.hwnd:
            return
        geometry = self._geometry()
        front = _user32.GetForegroundWindow()
        focused = bool(front) and (int(front) == self.target or
                                   int(_user32.GetAncestor(wintypes.HWND(front), GA_ROOT)) == self.target)
        if not geometry or (not focused and not os.environ.get("SAKURA_OVERLAY_FORCE")):
            if self._visible:
                _user32.ShowWindow(wintypes.HWND(self.hwnd), 0)
                self._visible = False
            return
        x, y, width, height = geometry
        with self._lock:
            dirty, rows = self._dirty, list(self.rows)
            self._dirty = False
        if not dirty and self._visible and geometry == self._last_geometry:
            return
        if width < 32 or height < 32:
            return
        image = render(rows if self.size == (width,height) else [], width, height)
        self._paint(image, x, y)
        self._last_geometry = geometry
        if not self._visible:
            _user32.ShowWindow(wintypes.HWND(self.hwnd), 4)  # SW_SHOWNOACTIVATE
            self._visible = True

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def close(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.5)
        self._thread = None
        self.rows = []
