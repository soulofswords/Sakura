"""Deterministic everyday commands, without waiting for model generation."""
import re
import webbrowser
import os
import subprocess
import threading
import time
import sys
import json
from pathlib import Path
from urllib.parse import quote_plus


def normalize(text, assistant_name="Sakura"):
    """Speech/name cleanup shared by command routing and background sequences."""
    # Typed text must keep its capitalisation, so only the command before it is normalised.
    pieces = re.split(r'(\btype\b\s*:?\s+)', text, maxsplit=1, flags=re.I)
    if len(pieces) == 3:
        head = _normalize_plain(pieces[0] + pieces[1], assistant_name)
        tail = pieces[2].strip().rstrip('.!?')
        if tail:
            return head + ' ' + tail
    return _normalize_plain(text, assistant_name)


def _normalize_plain(text, assistant_name="Sakura"):
    command = re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip().rstrip('.!?')
    command = re.sub(r'\bu\b', 'you', command)
    name = re.escape(str(assistant_name).lower().strip() or 'sakura')
    command = re.sub(rf'^(?:hey[,!. ]+)?{name}[,!. ]+', '', command)
    command = re.sub(r'^hey[,!. ]+(?=(?:can|could|would|please|open|launch|start)\b)', '', command)
    command = re.sub(r'(?:[, ]+(?:for me|please))+$', '', command).strip()
    # Speech often includes an acknowledgement, the assistant's name, or a
    # polite lead-in before the actual command. Strip only anchored prefixes.
    for _ in range(4):
        previous = command
        command = re.sub(r'^(?:(?:ok(?:ay)?|alright)(?: then)?|(?:hey )?sakura)[,!. ]+', '', command)
        command = re.sub(r'^(?:please|(?:what )?(?:can|could|would) you(?: please)?|i want you to)[, ]+', '', command)
        # Continuations carry a discourse lead-in: "Now, decrease it to 20%" is one command.
        command = re.sub(r'^(?:now|so|and|but|well|then|also)[, ]+', '', command)
        if command == previous:
            break
    command = re.sub(r'[, ]+please$', '', command).strip().rstrip('.!?')
    return re.sub(r'\byou tube\b', 'youtube', command)


def background_sequence(text, computer_access=False, assistant_name="Sakura", channel="desktop", bindings=None):
    """Start an explicit multi-step sequence without blocking the reply. None when it is not one."""
    from assistant_tools import start_sequence
    return start_sequence(normalize(text, assistant_name), computer_access, assistant_name, channel, bindings)


def run_command(text, computer_access=False, assistant_name="Sakura", channel="desktop", bindings=None):
    # Parsed from the raw sentence so typed text keeps its capitalisation.
    from desktop_control import parse_command, parse_media, execute_action
    # Media keys are handled by Windows globally, so they never need the focused window
    # that desktop.press requires. Parsed first so they cannot be read as ordinary keys.
    media = parse_media(text)
    if media:
        if not computer_access:
            return 'Enable computer access in Settings first, and I can press media keys for you.'
        return execute_action('media.press', {'key': media})['reply']
    desktop = parse_command(text)
    if desktop:
        if not computer_access:
            return 'Enable computer access in Settings first, and I can click, type or press keys for you.'
        return execute_action(desktop['action'], desktop['arguments'])['reply']
    from assistant_reminders import reminders
    command = normalize(text, assistant_name)
    from calendar_chat import calendar_command
    calendar_reply=calendar_command(command,channel)
    if calendar_reply is not None:return calendar_reply
    # A Drive lookup is a read: it belongs in the conversation rather than an Agent task
    # that would ask which workspace folder to use.
    from drive_chat import drive_command
    drive_reply=drive_command(command,channel)
    if drive_reply is not None:return drive_reply
    # Use the same speech/name normalization for local utilities as app commands.
    from assistant_tools import handle_command
    tool_reply=handle_command(command,computer_access,assistant_name,channel,bindings)
    if tool_reply is not None:return tool_reply
    reminder_reply = reminders.command(command)
    if reminder_reply is not None:
        return reminder_reply
    from local_clock import clock_command
    clock_reply=clock_command(command)
    if clock_reply:return clock_reply
    from steam_commands import run_steam_command
    steam_reply = run_steam_command(command, computer_access)
    if steam_reply is not None:
        return steam_reply
    browser_names = {'chrome': ('Google Chrome', 'Google/Chrome/Application/chrome.exe'),
                     'edge': ('Microsoft Edge', 'Microsoft/Edge/Application/msedge.exe')}
    browser_match = re.fullmatch(r'(?:open|launch|start|run|use) (?:(?:the|google|microsoft) )?(chrome|edge)(?: browser)?', command)
    if browser_match:
        browser = browser_match.group(1)
        label, relative = browser_names[browser]
        if not computer_access:
            return f'Enable computer access in Settings first, and I can open {label} for you.'
        if sys.platform == 'darwin':
            app_path = next((root / (label + '.app') for root in (Path('/Applications'), Path.home() / 'Applications')
                             if (root / (label + '.app')).is_dir()), None)
            if app_path is None:
                return f"I couldn't find {label} installed on this computer."
            try:
                subprocess.Popen(['/usr/bin/open', '-a', str(app_path), 'https://www.google.com'], shell=False)
                return f'Opening {label}.'
            except OSError:
                return f"I couldn't start {label}. Try opening it manually once."
        candidates = [Path(os.environ.get('PROGRAMFILES', r'C:\Program Files')) / relative,
                      Path(os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)')) / relative,
                      Path(os.environ.get('LOCALAPPDATA', '')) / relative]
        executable = next((path for path in candidates if path.is_file()), None)
        if not executable:
            return f"I couldn't find {label} installed on this computer."
        try:
            subprocess.Popen([str(executable), '--new-window', 'https://www.google.com'], shell=False)
            return f'Opening {label}.'
        except OSError:
            return f"I couldn't start {label}. Try opening it manually once."
    sites = {'youtube': ('YouTube', 'https://www.youtube.com'),
             'google': ('Google', 'https://www.google.com'),
             'github': ('GitHub', 'https://github.com'),
             'twitch': ('Twitch', 'https://www.twitch.tv')}
    target = None
    label = None
    for name, (display, url) in sites.items():
        if command in {f'open {name}', f'launch {name}', f'go to {name}', f'start {name}', f'run {name}', f'use {name}'}:
            target, label = url, display
            break
    if command in {'search', 'do a search', 'search something', 'search google', 'search youtube'}:
        return 'What would you like me to search for?'
    youtube = re.fullmatch(r'(?:search youtube(?: for)?|find on youtube) (.+)', command)
    if not youtube:
        youtube = re.fullmatch(r'(?:search(?: for)?|find) (.+?) on youtube', command)
    if not youtube:
        youtube = re.fullmatch(r'open youtube and search(?: for)? (.+)', command)
    search = None if youtube else re.fullmatch(r'(?:search(?: (?:google|the web))?(?: for)?|google) (.+)', command)
    if search:
        target = 'https://www.google.com/search?q=' + quote_plus(search.group(1))
        label = 'Google search'
    elif youtube:
        target = 'https://www.youtube.com/results?search_query=' + quote_plus(youtube.group(1))
        label = 'YouTube search'
    if target:
        if not computer_access:
            return 'Enable computer access in Settings first, and I can open that for you.'
        try:
            return f'Opening {label}.' if webbrowser.open(target, new=2) else f"I couldn't open {label} in your browser."
        except OSError:
            return f"I couldn't open {label} in your browser."
    app_match = re.fullmatch(r'(?:open|launch|start|run) (.{1,100})', command)
    if not app_match:
        app_match = re.fullmatch(r'use (?:the )?(calculator|notepad|paint)', command)
    if app_match:
        label = app_match.group(1)
        if not computer_access:
            return 'Enable computer access in Settings first, and I can open installed apps for you.'
        return open_installed_app(label)
    return None


def open_installed_app(name):
    # Resolve installed shortcuts, not arbitrary executable paths or commands.
    def normalized(value):
        return re.sub(r'[^\w]', '', value.casefold())
    requested = normalized(name)
    aliases = {'obs':'obsstudio', 'vscode':'visualstudiocode',
               'word':'microsoftword', 'excel':'microsoftexcel',
               'powerpoint':'microsoftpowerpoint', 'calc':'calculator'}
    wanted = {requested, aliases.get(requested, requested)}
    def matching(label):
        return normalized(label) in wanted
    if sys.platform == 'win32':
        system = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32'
        builtins = {'notepad':'notepad.exe','calculator':'calc.exe','paint':'mspaint.exe'}
        executable = next((builtins[key] for key in wanted if key in builtins), None)
        try:
            if executable:
                subprocess.Popen([str(system / executable)], shell=False)
                return f'Opening {name}.'
            roots = [Path(os.environ.get('APPDATA',''))/'Microsoft/Windows/Start Menu/Programs',
                     Path(os.environ.get('PROGRAMDATA',r'C:\ProgramData'))/'Microsoft/Windows/Start Menu/Programs']
            matches = {p.resolve() for root in roots if root.is_dir() for p in root.rglob('*.lnk')
                       if matching(p.stem)}
            if len(matches)==1:
                os.startfile(str(next(iter(matches))))
                return f'Opening {name}.'
            if len(matches)>1:
                return f'More than one installed shortcut matches {name}. Please use a more specific app name.'
            # Store-packaged apps may have no .lnk. Ask Windows for registered
            # Start-menu app IDs, then launch only an exact matching result.
            result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                                     '[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress'],
                                    capture_output=True, text=True, encoding='utf-8', errors='replace',
                                    timeout=8, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if result.returncode == 0 and result.stdout.strip():
                entries = json.loads(result.stdout)
                if isinstance(entries, dict): entries = [entries]
                ids = {entry['AppID'] for entry in entries if matching(entry.get('Name',''))
                       and isinstance(entry.get('AppID'), str) and entry['AppID']}
                if len(ids) == 1:
                    os.startfile('shell:AppsFolder\\' + next(iter(ids)))
                    return f'Opening {name}.'
                if len(ids) > 1:
                    return f'More than one installed app matches {name}. Please use its exact Start menu name.'
        except (subprocess.TimeoutExpired, ValueError):
            return f'I could not check the Windows app list for {name}. Please try again.'
        except OSError:
            return f'I could not start {name}.'
    elif sys.platform == 'darwin':
        matches = [p for root in (Path('/Applications'),Path.home()/'Applications')
                   for p in root.glob('*.app') if normalized(p.stem)==normalized(name)]
        if len(matches)==1:
            try:
                subprocess.Popen(['/usr/bin/open','-a',str(matches[0])],shell=False)
                return f'Opening {name}.'
            except OSError:
                return f'I could not start {name}.'
    return f'I could not find an installed app named {name}. Try its exact Start menu name.'


# Phone chat has a closed command vocabulary. Never feed it into the desktop
# launcher, planner, arbitrary input, or multi-step command executor.
_PHONE_CLOSE = re.compile(r'close all (?:(chrome|edge|firefox) |browser )?tabs(?: (?:in|on) (?:my |the )?(pc|computer|chrome|edge|firefox))?')
_PHONE_OPEN = re.compile(r'(?:open|launch|start) (calculator|notepad|paint|chrome|edge)(?: on (?:my |the )?(?:pc|computer))?')
_PHONE_BLOCK = re.compile(r'^(?:open|launch|start|run|press|hit|type|click|scroll|kill|close)\b|^agent\s*:')
_phone_close_lock = threading.Lock()
_PHONE_BROWSERS = {'chrome.exe': 'Chrome_WidgetWin_1', 'msedge.exe': 'Chrome_WidgetWin_1', 'firefox.exe': 'MozillaWindowClass'}


def _browser_windows(browser):
    import ctypes
    from ctypes import wintypes
    import psutil

    user32 = ctypes.WinDLL('user32', use_last_error=True)
    enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_callback, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    windows = []

    @enum_callback
    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # GW_OWNER
            return True
        window_class = ctypes.create_unicode_buffer(128)
        if not user32.GetClassNameW(hwnd, window_class, len(window_class)):
            return True
        if window_class.value not in _PHONE_BROWSERS.values():
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            process = psutil.Process(pid.value)
            executable = Path(process.exe()).name.casefold()
            if (executable == browser or browser is None) and _PHONE_BROWSERS.get(executable) == window_class.value:
                windows.append((hwnd, pid.value, process.create_time(), executable))
        except (psutil.Error, OSError):
            pass
        return True

    if not user32.EnumWindows(visit, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return windows


def _post_browser_close(hwnd):
    import ctypes
    from ctypes import wintypes
    post = ctypes.WinDLL('user32', use_last_error=True).PostMessageW
    post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    post.restype = wintypes.BOOL
    return bool(post(hwnd, 0x0010, 0, 0))  # WM_CLOSE, so the browser handles unload prompts.


def phone_pc_reply(text, settings):
    import time
    from assistant_tools import classify, execute

    cfg = settings()
    command = normalize(text, cfg.get('assistant_name', 'Sakura'))
    close = _PHONE_CLOSE.fullmatch(command)
    launch = _PHONE_OPEN.fullmatch(command)
    if close and close[1] and close[2] in ('chrome', 'edge', 'firefox') and close[1] != close[2]:
        return 'Choose one browser to close.'
    blocked = 'That PC action is unavailable from the phone. You can ask for PC status, adjust volume, open supported apps, or request to close browser tabs.'
    if not close and not launch and (_PHONE_BLOCK.search(command) or re.search(r'\b(?:cmd(?:\.exe)?|powershell|pwsh|windows terminal)\b', command)):
        return blocked
    try:
        action = classify(command) if not close and not launch else None
    except ValueError:
        return blocked
    if action and action[0] not in ('system.status', 'audio.volume'):
        return blocked
    if not (close or launch or action):
        return None

    def enabled(current):
        return bool(current.get('computer_control_enabled') and current.get('phone_system_access_enabled')
                    and current.get('conversation_mode') == 'teacher')

    if not enabled(cfg):
        return 'On the PC, enable Teacher mode, computer access, and Phone permissions → Allow paired phones to use PC system tools.'
    if action:
        return execute(*action)['reply']
    if launch:
        name = launch[1]
        if name in ('chrome', 'edge'):
            return run_command('open ' + name, computer_access=True)
        if sys.platform != 'win32':
            return 'This phone app-launch command is currently available on Windows.'
        return open_installed_app(name)

    if sys.platform != 'win32':
        return 'Closing browser tabs from a paired phone is currently available on Windows.'
    from native_consent import confirm
    requested = close[1] or close[2]
    browser = {'chrome':'chrome.exe','edge':'msedge.exe','firefox':'firefox.exe'}.get(requested)
    if not _phone_close_lock.acquire(blocking=False):
        return 'A browser close request is already waiting for approval on the PC.'
    try:
        targets = _browser_windows(browser)
        if not targets:
            return 'I found no open supported browser windows on the PC.'
        started = time.monotonic()
        if not confirm('Close browser tabs', {'source':'Paired phone', 'windows':len(targets),
                'browsers':sorted({target[3] for target in targets}),
                'action':'Close these browser windows and their tabs. Unsaved pages may prompt you.'}):
            return 'Browser close request cancelled on the PC.'
        if time.monotonic() - started > 90 or not enabled(settings()):
            return 'The phone request expired or PC access was disabled. No close requests were sent.'
        current = set(_browser_windows(browser))
        sent = sum(_post_browser_close(target[0]) for target in targets if target in current)
        return (f'I sent a close request to {sent} browser window(s). The browser may still be waiting for an unsaved-page prompt.'
                if sent else 'The reviewed browser windows changed. No close requests were sent.')
    except (OSError, PermissionError):
        return 'I could not finish the browser close request on this PC.'
    finally:
        _phone_close_lock.release()


_POWER_OFF = re.compile(r'(?:shut\s*down|power off|turn off) (?:my |the |this )?(?:pc|computer)(?: now)?')
_GAME_PROMPT = re.compile(r'(?:(?:open|launch|start|play) (?:a |some )?(?:video )?game|(?:list|show|find) (?:my |the )?installed games)(?: for me)?(?: on (?:my |the )?(?:pc|computer))?')
_GAME_PICK = re.compile(r'(?:open|launch|start|play) (?:the game )?(.+?)(?: on (?:my |the )?(?:pc|computer))?')
_PHONE_TRACKING = re.compile(r'(start|stop|calibrate) (?:my |the )?(?:paired )?phone(?: face| camera)? tracking')
_power_lock = threading.Lock()
_game_lock = threading.Lock()
_game_questions = {}


def _can_use_paired_pc(cfg, phone):
    return (cfg.get('conversation_mode') == 'teacher' and cfg.get('computer_control_enabled')
            and (not phone or cfg.get('phone_system_access_enabled')))


def _request_windows_shutdown():
    import ctypes
    from ctypes import wintypes as w

    class Luid(ctypes.Structure):
        _fields_ = [('low', w.DWORD), ('high', w.LONG)]

    class Privileges(ctypes.Structure):
        _fields_ = [('count', w.DWORD), ('luid', Luid), ('attributes', w.DWORD)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    advapi.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    advapi.LookupPrivilegeValueW.argtypes = [w.LPCWSTR, w.LPCWSTR, ctypes.POINTER(Luid)]
    advapi.AdjustTokenPrivileges.argtypes = [w.HANDLE, w.BOOL, ctypes.POINTER(Privileges), w.DWORD,
                                             ctypes.POINTER(Privileges), ctypes.POINTER(w.DWORD)]
    advapi.InitiateSystemShutdownExW.argtypes = [w.LPWSTR, w.LPWSTR, w.DWORD, w.BOOL, w.BOOL, w.DWORD]
    token = w.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x28, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        requested, previous, length = Privileges(), Privileges(), w.DWORD()
        requested.count, requested.attributes = 1, 2
        if not advapi.LookupPrivilegeValueW(None, 'SeShutdownPrivilege', ctypes.byref(requested.luid)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not advapi.AdjustTokenPrivileges(token, False, ctypes.byref(requested), ctypes.sizeof(previous),
                                            ctypes.byref(previous), ctypes.byref(length)) or ctypes.get_last_error():
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            # Give the phone time to receive the result, and leave app closure to Windows.
            if not advapi.InitiateSystemShutdownExW(None, 'Sakura: approved shutdown', 30, False, False, 0x80000000):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            advapi.AdjustTokenPrivileges(token, False, ctypes.byref(previous), 0, None, None)
    finally:
        kernel.CloseHandle(token)


def paired_power_or_game(text, settings, phone=False, phone_identity=None):
    cfg = settings()
    command = normalize(text, cfg.get('assistant_name', 'Sakura'))
    allowed = _can_use_paired_pc(cfg, phone)
    if _POWER_OFF.fullmatch(command):
        if not allowed:
            return 'Enable Teacher mode and computer access on the PC first.' + (' Also enable phone system tools.' if phone else '')
        if sys.platform != 'win32':
            return 'Shutdown through Sakura is currently available on Windows.'
        if not _power_lock.acquire(blocking=False):
            return 'A shutdown request is already awaiting PC approval.'
        try:
            from native_consent import confirm
            started = time.monotonic()
            if not confirm('Shut down this PC', {'source':'Paired phone' if phone else 'Companion',
                    'action':'Shut down Windows in 30 seconds. Save your work before approving.'}):
                return 'Shutdown cancelled.'
            if time.monotonic() - started > 70 or not _can_use_paired_pc(settings(), phone):
                return 'The shutdown request expired or PC access changed.'
            _request_windows_shutdown()
            return 'Windows accepted the shutdown request. Shutdown is scheduled in 30 seconds.'
        except OSError:
            return 'Windows could not schedule the shutdown.'
        finally:
            _power_lock.release()

    if not phone and (tracking := _PHONE_TRACKING.fullmatch(command)):
        if not allowed:
            return 'Enable Teacher mode and computer access on the PC first.'
        from mobile_link import link
        try:
            link.control_tracking({'action':tracking[1]})
        except ValueError as error:
            return str(error)
        return 'Tracking request sent. Keep the paired phone open in Sakura Mobile.'

    scope = phone_identity if phone else 'desktop'
    with _game_lock:
        now = time.monotonic()
        for key in list(_game_questions):
            if _game_questions[key] <= now:
                del _game_questions[key]
        awaiting = scope in _game_questions
    show = _GAME_PROMPT.fullmatch(command)
    pick = _GAME_PICK.fullmatch(command)
    if not show and not pick and not awaiting:
        return None
    explicit = bool(show or command.startswith(('play ', 'open the game ', 'launch the game ', 'start the game ')))
    if not allowed and not explicit:
        return None
    if not allowed:
        return 'Enable Teacher mode and computer access on the PC first.' + (' Also enable phone system tools.' if phone else '')

    if phone and re.search(r'\b(?:cmd(?:\.exe)?|powershell|pwsh|windows terminal|command prompt)\b', command):
        return 'Shell commands and terminals are unavailable from paired phones.'
    from steam_commands import installed_games, launch_installed_game, normalize_game_name
    games = list({game['url']:game for game in installed_games()}.values())
    if show:
        if not games:
            return 'I found no installed games in the Steam and Epic libraries on this PC.'
        if scope:
            with _game_lock:
                if len(_game_questions) >= 64:
                    _game_questions.pop(next(iter(_game_questions)))
                _game_questions[scope] = now + 120
        names = sorted({game['name'] for game in games}, key=str.casefold)
        suffix = ' You can name another installed Steam or Epic title.' if len(names) > 12 else ''
        return 'Which game would you like to play? Installed: ' + ', '.join(names[:12]) + '.' + suffix
    name = pick[1] if pick else command
    store_match = re.fullmatch(r'(.+?) (?:from|on) (steam|epic(?: games)?)', name)
    store = store_match[2].split()[0] if store_match else None
    name = store_match[1] if store_match else name
    requested = normalize_game_name(name)
    matches = [game for game in games if requested and normalize_game_name(game['name']) == requested
               and (store is None or game['store'] == store)]
    if not matches:
        if not explicit:
            return None
        return 'I did not find that title in the installed Steam and Epic libraries.'
    if len(matches) != 1:
        return 'I found more than one match. Say the exact game title and add “from Steam” or “from Epic”.'
    with _game_lock:
        _game_questions.pop(scope,None)
    return launch_installed_game(matches[0])
