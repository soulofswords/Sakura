"""Lazy Apple APIs: importing this module is safe on Windows too."""
import os
import time


def _quartz():
    try:
        import Quartz
    except ImportError as error:
        raise OSError('macOS input needs pyobjc-framework-Quartz. Install requirements-macos.txt first.') from error
    return Quartz


def _appkit():
    try:
        import AppKit
    except ImportError as error:
        raise OSError('macOS input needs pyobjc-framework-Cocoa. Install requirements-macos.txt first.') from error
    return AppKit


def input_ready():
    import importlib.util
    try:
        return importlib.util.find_spec('Quartz') is not None and importlib.util.find_spec('AppKit') is not None
    except (ImportError, ValueError):
        return False


def require_input_access():
    quartz = _quartz()
    preflight = getattr(quartz, 'CGPreflightPostEventAccess', None)
    if callable(preflight) and not preflight():
        raise OSError('macOS Accessibility permission is required for Sakura to move the pointer, click, type or '
                      'press keys. Enable it in System Settings > Privacy & Security > Accessibility, then try again.')
    return quartz


def displays():
    """Active displays primary first, in global top-left point coordinates."""
    quartz = _quartz()
    error, active, count = quartz.CGGetActiveDisplayList(32, None, None)
    if error:
        raise OSError('macOS did not report active displays.')
    main_id = quartz.CGMainDisplayID()
    rows = []
    for display in list(active)[:int(count)]:
        bounds = quartz.CGDisplayBounds(display)
        rows.append({'x': int(round(bounds.origin.x)), 'y': int(round(bounds.origin.y)),
                     'width': int(round(bounds.size.width)), 'height': int(round(bounds.size.height)),
                     'primary': display == main_id})
    if not rows:
        raise OSError('macOS did not report any active display.')
    rows.sort(key=lambda row: (not row['primary'], row['y'], row['x']))
    return [dict(row, index=index) for index, row in enumerate(rows, 1)]


def combined_bounds(layout=None):
    rows = list(layout if layout is not None else displays())
    if not rows:
        raise OSError('No active display was found.')
    left = min(int(row['x']) for row in rows)
    top = min(int(row['y']) for row in rows)
    right = max(int(row['x']) + int(row['width']) for row in rows)
    bottom = max(int(row['y']) + int(row['height']) for row in rows)
    return left, top, right - left, bottom - top


def cursor_pixel():
    quartz = _quartz()
    point = quartz.CGEventGetLocation(quartz.CGEventCreate(None))
    return int(round(point.x)), int(round(point.y))


def move_cursor(x, y):
    quartz = require_input_access()
    event = quartz.CGEventCreateMouseEvent(None, quartz.kCGEventMouseMoved,
                                           (float(x), float(y)), quartz.kCGMouseButtonLeft)
    quartz.CGEventPost(quartz.kCGHIDEventTap, event)


def mouse_click(x, y, button='left', count=1):
    if button not in ('left', 'right'):
        raise ValueError('I can only click with the left or right button.')
    quartz = require_input_access()
    right = button == 'right'
    down_type = quartz.kCGEventRightMouseDown if right else quartz.kCGEventLeftMouseDown
    up_type = quartz.kCGEventRightMouseUp if right else quartz.kCGEventLeftMouseUp
    mouse_button = quartz.kCGMouseButtonRight if right else quartz.kCGMouseButtonLeft
    clicks = max(1, min(3, int(count or 1)))
    for number in range(1, clicks + 1):
        for event_type in (down_type, up_type):
            event = quartz.CGEventCreateMouseEvent(None, event_type, (float(x), float(y)), mouse_button)
            if clicks > 1:
                quartz.CGEventSetIntegerValueField(event, quartz.kCGMouseEventClickState, number)
            quartz.CGEventPost(quartz.kCGHIDEventTap, event)


def mouse_button(button, phase, x, y):
    if button not in ('left', 'right'):
        raise ValueError('I can drag with the left or right button only.')
    if phase not in ('down', 'up', 'drag'):
        raise ValueError('Unsupported mouse button phase.')
    quartz = require_input_access()
    right = button == 'right'
    if phase == 'down':
        event_type = quartz.kCGEventRightMouseDown if right else quartz.kCGEventLeftMouseDown
    elif phase == 'up':
        event_type = quartz.kCGEventRightMouseUp if right else quartz.kCGEventLeftMouseUp
    else:
        event_type = quartz.kCGEventRightMouseDragged if right else quartz.kCGEventLeftMouseDragged
    mouse_button = quartz.kCGMouseButtonRight if right else quartz.kCGMouseButtonLeft
    event = quartz.CGEventCreateMouseEvent(None, event_type, (float(x), float(y)), mouse_button)
    quartz.CGEventPost(quartz.kCGHIDEventTap, event)


def type_text(text):
    require_input_access()
    try:
        from pynput.keyboard import Controller
    except ImportError as error:
        raise OSError('macOS typing needs pynput. Install requirements-macos.txt first.') from error
    Controller().type(str(text))


_MAC_MODIFIERS = {
    'ctrl': (59, 0x40000), 'control': (59, 0x40000),
    'shift': (56, 0x20000),
    'alt': (58, 0x80000), 'option': (58, 0x80000),
    'cmd': (55, 0x100000), 'command': (55, 0x100000), 'meta': (55, 0x100000),
    'win': (55, 0x100000), 'windows': (55, 0x100000),
}

_MAC_KEYCODES = {
    'a': 0, 's': 1, 'd': 2, 'f': 3, 'h': 4, 'g': 5, 'z': 6, 'x': 7, 'c': 8, 'v': 9,
    'b': 11, 'q': 12, 'w': 13, 'e': 14, 'r': 15, 'y': 16, 't': 17,
    '1': 18, '2': 19, '3': 20, '4': 21, '6': 22, '5': 23, '=': 24, 'equals': 24,
    '9': 25, '7': 26, '-': 27, 'minus': 27, 'dash': 27, '8': 28, '0': 29, ']': 30,
    'o': 31, 'u': 32, '[': 33, 'i': 34, 'p': 35, 'return': 36, 'enter': 36, 'l': 37, 'j': 38,
    "'": 39, 'apostrophe': 39, 'k': 40, ';': 41, 'semicolon': 41, '\\': 42, ',': 43, 'comma': 43,
    '/': 44, 'slash': 44, 'n': 45, 'm': 46, '.': 47, 'period': 47, 'dot': 47, 'tab': 48,
    'space': 49, '`': 50, 'backtick': 50, 'backspace': 51, 'delete': 51, 'esc': 53, 'escape': 53,
    'f1': 122, 'f2': 120, 'f3': 99, 'f4': 118, 'f5': 96, 'f6': 97, 'f7': 98, 'f8': 100,
    'f9': 101, 'f10': 109, 'f11': 103, 'f12': 111, 'home': 115, 'pageup': 116, 'pgup': 116,
    'end': 119, 'forwarddelete': 117, 'del': 117, 'pagedown': 121, 'pgdn': 121,
    'left': 123, 'right': 124, 'down': 125, 'up': 126, 'capslock': 57,
}


def press_keys(names):
    names = [str(name).strip().lower() for name in names if str(name).strip()]
    if not names or len(names) > 4:
        raise ValueError('Use up to four keys, for example ctrl plus s.')
    modifiers = []
    main_keys = []
    for name in names:
        if name in _MAC_MODIFIERS:
            modifiers.append(_MAC_MODIFIERS[name])
        elif name in _MAC_KEYCODES:
            main_keys.append(_MAC_KEYCODES[name])
        else:
            raise ValueError('I do not know the key ' + name + '.')
    if len(main_keys) > 1:
        raise ValueError('Use one main key with modifiers, for example ctrl+s.')
    quartz = require_input_access()
    flags = 0
    for _, flag in modifiers:
        flags |= flag

    def post(code, down, event_flags):
        event = quartz.CGEventCreateKeyboardEvent(None, int(code), bool(down))
        quartz.CGEventSetFlags(event, int(event_flags))
        quartz.CGEventPost(quartz.kCGHIDEventTap, event)

    pressed = 0
    for code, flag in modifiers:
        pressed |= flag
        post(code, True, pressed)
    if main_keys:
        post(main_keys[0], True, flags)
        post(main_keys[0], False, flags)
    remaining = flags
    for code, flag in reversed(modifiers):
        remaining &= ~flag
        post(code, False, remaining)


def scroll(direction, amount=3):
    if direction not in ('up', 'down'):
        raise ValueError('Scroll up or down.')
    amount = max(1, min(10, int(amount)))
    quartz = require_input_access()
    delta = amount if direction == 'up' else -amount
    event = quartz.CGEventCreateScrollWheelEvent(None, quartz.kCGScrollEventUnitLine, 1, delta)
    quartz.CGEventPost(quartz.kCGHIDEventTap, event)


def _window_rows():
    quartz = _quartz()
    appkit = _appkit()
    options = quartz.kCGWindowListOptionOnScreenOnly | quartz.kCGWindowListExcludeDesktopElements
    infos = quartz.CGWindowListCopyWindowInfo(options, quartz.kCGNullWindowID) or []
    front = appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
    front_pid = int(front.processIdentifier()) if front is not None else -1
    found = []
    for info in infos:
        try:
            if int(info.get(quartz.kCGWindowLayer, 0) or 0) != 0:
                continue
            pid = int(info.get(quartz.kCGWindowOwnerPID, 0) or 0)
            if pid == os.getpid():
                continue
            bounds = info.get(quartz.kCGWindowBounds) or {}
            x = int(round(float(bounds.get('X', bounds.get('x', 0)))))
            y = int(round(float(bounds.get('Y', bounds.get('y', 0)))))
            width = int(round(float(bounds.get('Width', bounds.get('width', 0)))))
            height = int(round(float(bounds.get('Height', bounds.get('height', 0)))))
            if width < 80 or height < 60:
                continue
            title = ' '.join(str(info.get(quartz.kCGWindowName) or '').split())
            owner = ' '.join(str(info.get(quartz.kCGWindowOwnerName) or '').split())
            title = title or owner
            handle = int(info.get(quartz.kCGWindowNumber, 0) or 0)
            if not title or not handle:
                continue
            found.append({'handle': handle, 'title': title[:160], 'x': x, 'y': y,
                          'width': width, 'height': height, 'focused': pid == front_pid,
                          'owner_pid': pid})
        except (TypeError, ValueError, KeyError):
            continue
    found.sort(key=lambda row: (not row['focused'], -(row['width'] * row['height'])))
    return found[:40]


def windows():
    return [{key: row[key] for key in ('handle', 'title', 'x', 'y', 'width', 'height', 'focused')}
            for row in _window_rows()]


def focus_window(handle):
    handle = int(handle)
    row = next((item for item in _window_rows() if item['handle'] == handle), None)
    if row is None:
        raise ValueError('That window no longer exists. List the windows again.')
    appkit = _appkit()
    app = appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(row['owner_pid'])
    if app is None:
        raise ValueError('That app is no longer running. List the windows again.')
    options = getattr(appkit, 'NSApplicationActivateIgnoringOtherApps', 1 << 1)
    try:
        app.activateWithOptions_(options)
    except Exception as error:
        raise ValueError('macOS did not let Sakura bring that window forward.') from error
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        front = appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is not None and int(front.processIdentifier()) == row['owner_pid']:
            return handle
        time.sleep(0.05)
    raise ValueError('macOS did not give that window focus, so nothing was typed. '
                     'Bring it forward yourself and try again.')


def cursor_position():
    import Quartz
    bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    point = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return {'x': (point.x - bounds.origin.x) / max(1, bounds.size.width) * 2 - 1,
            'y': (point.y - bounds.origin.y) / max(1, bounds.size.height) * 2 - 1}


def mask_companion(image, window):
    """Pillow's Retina capture is 2x; normalize to logical main-display pixels."""
    import Quartz
    from PIL import ImageDraw
    bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    image = image.resize((int(bounds.size.width), int(bounds.size.height)))
    if window:
        left = max(0, int(window['x'] - bounds.origin.x))
        top = max(0, int(window['y'] - bounds.origin.y))
        right = min(image.width, int(window['x'] - bounds.origin.x + window['width']))
        bottom = min(image.height, int(window['y'] - bounds.origin.y + window['height']))
        if right > left and bottom > top:
            ImageDraw.Draw(image).rectangle((left, top, right, bottom), fill=(24, 24, 24))
    return image


def start_hotkey(callback, shortcut='<ctrl>+<shift>+t'):
    """Never enable click-through without a global recovery shortcut."""
    try:
        import Quartz
        if not Quartz.AXIsProcessTrusted():
            print('  Allow Accessibility and Input Monitoring for Sakura/Python in macOS Settings to enable Ctrl+Shift+T.')
            return None
        from pynput.keyboard import GlobalHotKeys
        listener = GlobalHotKeys({shortcut: callback})
        listener.start()
        listener.wait()
        return listener if listener.is_alive() else None
    except Exception as exc:
        print(f'  macOS global shortcut unavailable: {exc}')
        return None


def foreground_game():
    from AppKit import NSWorkspace
    from game_detection import classify_game
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None or app.processIdentifier() == os.getpid():
        return {'detected': False, 'name': ''}
    url = app.executableURL()
    path = str(url.path()) if url else ''
    return {'detected': classify_game(path), 'name': str(app.localizedName() or ''),
            'pid': int(app.processIdentifier())}
