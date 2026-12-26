"""Focused checks for Sakura's computer-use additions: drag, hover, annotations, screenshot reading."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Imported before agent_runtime so the global runtime used on import stays inside this temp folder.
import config
_TEMP_ROOT = tempfile.TemporaryDirectory()
config.BASE_DIR = Path(_TEMP_ROOT.name)

import agent_computer_use
import agent_vision
import computer_overlay
import desktop_control
import macos_support
import agent_runtime
from agent_connections import Connections


def _mouse_flags(event):
    return int(event.mi.dwFlags)


class DesktopControlTests(unittest.TestCase):
    def test_smoothstep_and_lerp_endpoints(self):
        self.assertEqual(desktop_control._smooth(0), 0)
        self.assertEqual(desktop_control._smooth(1), 1)
        self.assertAlmostEqual(desktop_control._smooth(0.5), 0.5)
        self.assertEqual(desktop_control._lerp_point((10, 20), (110, 220), 0), (10, 20))
        self.assertEqual(desktop_control._lerp_point((10, 20), (110, 220), 1), (110, 220))
        midpoint = desktop_control._lerp_point((10, 20), (110, 220), 0.5)
        self.assertEqual(midpoint, (60, 120))

    def test_click_glides_then_presses_and_releases(self):
        sent = []
        with patch.object(desktop_control, 'screen_size', return_value=(1000, 800)), \
                patch.object(desktop_control, 'move_to') as move, \
                patch.object(desktop_control, '_send', side_effect=lambda *events: sent.extend(events)), \
                patch.object(desktop_control, '_target', {'hwnd': 0, 'point': None}), \
                patch.object(desktop_control.time, 'sleep'):
            desktop_control.click(120, 240)
        move.assert_called_once_with(120, 240, 0.14)
        self.assertEqual([_mouse_flags(event) for event in sent],
                         [desktop_control._MOUSE_LEFT_DOWN, desktop_control._MOUSE_LEFT_UP])

    def test_click_refuses_point_outside_primary_screen(self):
        with patch.object(desktop_control, 'screen_bounds', return_value=(0, 0, 100, 100)), \
                patch.object(desktop_control, '_send') as send:
            with self.assertRaises(ValueError):
                desktop_control.click(100, 50)
        send.assert_not_called()

    def test_drag_presses_moves_in_steps_and_releases(self):
        sent = []
        with patch.object(desktop_control, 'screen_size', return_value=(1000, 800)), \
                patch.object(desktop_control, 'move_to') as move, \
                patch.object(desktop_control, '_send', side_effect=lambda *events: sent.extend(events)), \
                patch.object(desktop_control, '_target', {'hwnd': 0, 'point': None}), \
                patch.object(desktop_control.time, 'sleep'):
            desktop_control.drag(100, 100, 400, 300, 'left', 0.2)
        move.assert_called_once_with(100, 100, 0.1)
        flags = [_mouse_flags(event) for event in sent]
        self.assertEqual(flags[0], desktop_control._MOUSE_LEFT_DOWN)
        self.assertEqual(flags[-1], desktop_control._MOUSE_LEFT_UP)
        moves = [flag for flag in flags[1:-1]
                 if flag == (desktop_control._MOUSE_MOVE | desktop_control._MOUSE_ABSOLUTE |
                             getattr(desktop_control, '_MOUSE_VIRTUALDESK', 0x4000))]
        self.assertGreaterEqual(len(moves), 6)

    def test_drag_releases_button_if_a_move_fails(self):
        flags = []

        def fake_send(*events):
            for event in events:
                flag = _mouse_flags(event)
                flags.append(flag)
                move_flag = (desktop_control._MOUSE_MOVE | desktop_control._MOUSE_ABSOLUTE |
                             getattr(desktop_control, '_MOUSE_VIRTUALDESK', 0x4000))
                if flag == move_flag and flags.count(flag) >= 3:
                    raise OSError('simulated move failure')

        with patch.object(desktop_control, 'screen_size', return_value=(1000, 800)), \
                patch.object(desktop_control, 'move_to'), \
                patch.object(desktop_control, '_send', side_effect=fake_send), \
                patch.object(desktop_control, '_target', {'hwnd': 0, 'point': None}), \
                patch.object(desktop_control.time, 'sleep'):
            with self.assertRaises(OSError):
                desktop_control.drag(100, 100, 400, 300, 'left', 0.2)
        self.assertEqual(flags[0], desktop_control._MOUSE_LEFT_DOWN)
        self.assertEqual(flags[-1], desktop_control._MOUSE_LEFT_UP)
        self.assertIn(desktop_control._MOUSE_LEFT_UP, flags[1:])

    def test_drag_rejects_same_start_and_end_out_of_bounds(self):
        with patch.object(desktop_control, 'screen_bounds', return_value=(0, 0, 100, 100)), \
                patch.object(desktop_control, '_send') as send:
            with self.assertRaises(ValueError):
                desktop_control.drag(10, 10, 150, 10)
        send.assert_not_called()


DISPLAYS = [
    {'index': 1, 'x': 0, 'y': 0, 'width': 1920, 'height': 1080, 'primary': True},
    {'index': 2, 'x': -1280, 'y': 0, 'width': 1280, 'height': 720, 'primary': False},
]


class DisplayLayoutTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.workspace = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def test_prepare_screenshot_monitor_binds_that_display_region(self):
        with patch.object(agent_computer_use, 'available', return_value=True), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            bindings, preview = agent_computer_use.prepare(
                'computer.screenshot', {'monitor': 2}, self.workspace)
        self.assertEqual(bindings['monitor'], 2)
        self.assertEqual(bindings['region'], {'x': -1280, 'y': 0, 'width': 1280, 'height': 720,
                                              'display': 2})
        self.assertEqual(bindings['displays'], DISPLAYS)
        self.assertEqual(preview['monitor'], 2)
        self.assertIn('display 2', preview['warning'])

    def test_prepare_screenshot_monitor_zero_binds_virtual_desktop(self):
        with patch.object(agent_computer_use, 'available', return_value=True), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            bindings, preview = agent_computer_use.prepare(
                'computer.screenshot', {'monitor': 0}, self.workspace)
        self.assertEqual(bindings['region'], {'x': -1280, 'y': 0, 'width': 3200, 'height': 1080,
                                              'display': 0})
        self.assertIn('all 2 displays', preview['warning'])

    def test_prepare_screenshot_rejects_unknown_monitor_and_monitor_with_window(self):
        with patch.object(agent_computer_use, 'available', return_value=True), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(agent_computer_use, 'windows', return_value=[
                    {'handle': 7, 'title': 'App', 'x': 10, 'y': 20, 'width': 400, 'height': 300,
                     'focused': True}]):
            with self.assertRaises(ValueError):
                agent_computer_use.prepare('computer.screenshot', {'monitor': 3}, self.workspace)
            with self.assertRaises(ValueError):
                agent_computer_use.prepare('computer.screenshot', {'monitor': 1, 'window': 7},
                                           self.workspace)
            with self.assertRaises(ValueError):
                agent_computer_use.prepare('computer.screenshot', {'monitor': True}, self.workspace)

    def test_execute_screenshot_uses_bound_monitor_region_and_origin(self):
        path = self.workspace / 'monitor.png'
        region = {'x': -1280, 'y': 0, 'width': 1280, 'height': 720, 'display': 2}
        bindings = {'screen': [1920, 1080], 'displays': DISPLAYS, 'screenshot': str(path),
                    'monitor': 2, 'region': region}
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch.object(agent_computer_use, '_grab',
                             return_value=(Image.new('RGB', (1280, 720), 'white'), [-1280, 0])) as grab:
            result = agent_computer_use.execute('computer.screenshot', {'monitor': 2}, bindings,
                                                self.workspace)
        grab.assert_called_once_with(area=None, region=region)
        self.assertEqual(result['origin'], [-1280, 0])
        self.assertTrue(Path(result['path']).is_file())
        self.assertEqual(result['displays'], DISPLAYS)

    def test_execute_refuses_changed_display_layout(self):
        path = self.workspace / 'shot.png'
        bindings = {'screen': [1920, 1080], 'displays': DISPLAYS, 'screenshot': str(path)}
        changed = [dict(DISPLAYS[0]), dict(DISPLAYS[1], x=-1600)]
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(agent_computer_use, 'displays', return_value=changed), \
                patch.object(agent_computer_use, '_grab') as grab:
            with self.assertRaises(ValueError):
                agent_computer_use.execute('computer.screenshot', {}, bindings, self.workspace)
        grab.assert_not_called()

    def test_windows_grab_crops_negative_monitor_from_virtual_desktop(self):
        virtual = Image.new('RGB', (3200, 1080), 'black')
        virtual.paste(Image.new('RGB', (1280, 720), 'white'), (0, 0))
        with patch.object(agent_computer_use, '_IS_WINDOWS', True), \
                patch.object(agent_computer_use, '_IS_MAC', False), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch('PIL.ImageGrab.grab', return_value=virtual) as grab:
            image, origin = agent_computer_use._grab(region={'x': -1280, 'y': 0, 'width': 1280,
                                                             'height': 720, 'display': 2})
        grab.assert_called_once_with(all_screens=True)
        self.assertEqual(image.size, (1280, 720))
        self.assertEqual(image.getpixel((10, 10)), (255, 255, 255))
        self.assertEqual(origin, [-1280, 0])

    def test_windows_virtual_desktop_bounds_and_input_coordinates(self):
        fake = ctypes_fake_user32({76: -1280, 77: 0, 78: 3200, 79: 1080, 0: 1920, 1: 1080})
        sent = []
        with patch.object(desktop_control, '_IS_WINDOWS', True), \
                patch.object(desktop_control.ctypes, 'windll', fake), \
                patch.object(desktop_control, '_send', side_effect=lambda *events: sent.extend(events)):
            bounds = desktop_control.desktop_bounds()
            desktop_control._absolute_move(-640, 360, bounds)
        self.assertEqual(bounds, (-1280, 0, 3200, 1080))
        event = sent[0]
        self.assertEqual(_mouse_flags(event),
                         desktop_control._MOUSE_MOVE | desktop_control._MOUSE_ABSOLUTE |
                         desktop_control._MOUSE_VIRTUALDESK)
        self.assertEqual(int(event.mi.dx), int(round(640 * 65535 / 3199)))
        self.assertEqual(int(event.mi.dy), int(round(360 * 65535 / 1079)))

    def test_click_accepts_coordinates_on_secondary_monitor(self):
        bounds = (-1280, 0, 3200, 1080)
        with patch.object(desktop_control, '_IS_WINDOWS', True), \
                patch.object(desktop_control, 'screen_bounds', return_value=bounds), \
                patch.object(desktop_control, '_guard_point'), \
                patch.object(desktop_control, 'move_to') as move, \
                patch.object(desktop_control, '_send') as send, \
                patch.object(desktop_control.time, 'sleep'):
            desktop_control.click(-640, 360)
        move.assert_called_once_with(-640, 360, 0.14)
        self.assertEqual(send.call_count, 1)


def ctypes_fake_user32(metrics):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    user32 = MagicMock()
    user32.GetSystemMetrics.side_effect = lambda index: metrics[index]
    return SimpleNamespace(user32=user32, gdi32=MagicMock())


class MacSupportTests(unittest.TestCase):
    def test_displays_reports_primary_first_and_negative_origin(self):
        class FakeQuartz:
            @staticmethod
            def CGGetActiveDisplayList(_limit, _active, _count):
                return 0, [202, 101], 2

            @staticmethod
            def CGMainDisplayID():
                return 101

            @staticmethod
            def CGDisplayBounds(display):
                if display == 101:
                    return SimpleNamespace(origin=SimpleNamespace(x=0, y=0),
                                           size=SimpleNamespace(width=1920, height=1080))
                return SimpleNamespace(origin=SimpleNamespace(x=-1280, y=0),
                                       size=SimpleNamespace(width=1280, height=720))

        with patch.dict(sys.modules, {'Quartz': FakeQuartz}):
            rows = macos_support.displays()
        self.assertEqual(rows, DISPLAYS)

    def test_press_keys_posts_modifier_and_key_events(self):
        posted = []

        class FakeQuartz:
            kCGHIDEventTap = 0
            kCGEventFlagMaskControl = 0x40000
            kCGEventFlagMaskShift = 0x20000
            kCGEventFlagMaskAlternate = 0x80000
            kCGEventFlagMaskCommand = 0x100000

            @staticmethod
            def CGPreflightPostEventAccess():
                return True

            @staticmethod
            def CGEventCreateKeyboardEvent(_source, code, down):
                return {'code': code, 'down': down, 'flags': 0}

            @staticmethod
            def CGEventSetFlags(event, flags):
                event['flags'] = flags

            @staticmethod
            def CGEventPost(tap, event):
                posted.append(dict(event, tap=tap))

        with patch.dict(sys.modules, {'Quartz': FakeQuartz}):
            macos_support.press_keys(['ctrl', 'shift', 't'])
        self.assertEqual([event['code'] for event in posted], [59, 56, 17, 17, 56, 59])
        self.assertEqual([event['down'] for event in posted], [True, True, True, False, False, False])
        self.assertEqual(posted[2]['flags'], 0x40000 | 0x20000)
        self.assertEqual(posted[3]['flags'], 0x40000 | 0x20000)

    def test_press_keys_refuses_without_accessibility_permission(self):
        class FakeQuartz:
            @staticmethod
            def CGPreflightPostEventAccess():
                return False

        with patch.dict(sys.modules, {'Quartz': FakeQuartz}):
            with self.assertRaises(OSError) as caught:
                macos_support.press_keys(['cmd', 's'])
        self.assertIn('Accessibility', str(caught.exception))

    def test_mac_desktop_control_delegates_to_quartz_helpers(self):
        with patch.object(desktop_control, '_IS_WINDOWS', False), \
                patch.object(desktop_control, '_IS_MAC', True), \
                patch.object(macos_support, 'input_ready', return_value=True), \
                patch.object(macos_support, 'displays', return_value=DISPLAYS), \
                patch.object(macos_support, 'cursor_pixel', return_value=(10, 10)), \
                patch.object(macos_support, 'move_cursor') as move_cursor, \
                patch.object(macos_support, 'mouse_click') as mouse_click, \
                patch.object(macos_support, 'mouse_button') as mouse_button, \
                patch.object(macos_support, 'type_text') as type_text, \
                patch.object(macos_support, 'press_keys') as press_keys, \
                patch.object(macos_support, 'scroll') as scroll, \
                patch.object(desktop_control.time, 'sleep'):
            self.assertTrue(desktop_control.available())
            self.assertEqual(desktop_control.screen_bounds(), (-1280, 0, 3200, 1080))
            desktop_control.click(-640, 360)
            desktop_control.drag(-640, 360, -600, 400, 'left', 0.1)
            desktop_control.type_text('hello')
            desktop_control.press('cmd+shift+t')
            desktop_control.scroll('down', 2)
        self.assertTrue(move_cursor.called)
        mouse_click.assert_called_once_with(-640, 360, 'left', 1)
        phases = [call.args[1] for call in mouse_button.call_args_list]
        self.assertEqual(phases[0], 'down')
        self.assertEqual(phases[-1], 'up')
        self.assertIn('drag', phases)
        type_text.assert_called_once_with('hello')
        press_keys.assert_called_once_with(['cmd', 'shift', 't'])
        scroll.assert_called_once_with('down', 2)

    def test_agent_windows_and_focus_delegate_to_macos_support(self):
        rows = [{'handle': 7, 'title': 'Notes', 'x': 10, 'y': 20, 'width': 400, 'height': 300,
                 'focused': True}]
        with patch.object(agent_computer_use, '_IS_WINDOWS', False), \
                patch.object(agent_computer_use, '_IS_MAC', True), \
                patch.object(agent_computer_use, 'input_available', return_value=True), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(macos_support, 'windows', return_value=rows), \
                patch.object(macos_support, 'focus_window', return_value=7) as focus:
            listed = agent_computer_use.windows()
            bindings, preview = agent_computer_use.prepare('computer.focus', {'handle': 7},
                                                           Path(tempfile.gettempdir()))
            result = agent_computer_use.execute('computer.focus', {'handle': 7}, bindings,
                                                Path(tempfile.gettempdir()))
        self.assertEqual(listed, rows)
        self.assertEqual(preview['window'], 'Notes')
        focus.assert_called_once_with(7)
        self.assertEqual(result['focused'], 7)

    def test_agent_prepare_annotations_on_mac_accepts_secondary_monitor(self):
        workspace = Path(tempfile.mkdtemp())
        try:
            with patch.object(agent_computer_use, '_IS_WINDOWS', False), \
                    patch.object(agent_computer_use, '_IS_MAC', True), \
                    patch.object(agent_computer_use, 'available', return_value=True), \
                    patch.object(agent_computer_use, 'input_available', return_value=True), \
                    patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                    patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                    patch.object(computer_overlay, 'available', return_value=True):
                bindings, preview = agent_computer_use.prepare(
                    'computer.annotate', {'shapes': [{'type': 'pointer', 'x': -1000, 'y': 100}]},
                    workspace)
            self.assertEqual(bindings['shapes'][0]['x'], -1000)
            self.assertEqual(bindings['displays'], DISPLAYS)
            self.assertNotIn('Windows only', preview['warning'])
        finally:
            import shutil
            shutil.rmtree(workspace, ignore_errors=True)

    def test_mac_grab_uses_display_selection_and_composes_all_displays(self):
        def fake_run(command, **kwargs):
            index = int(command[3])
            path = Path(command[-1])
            size = (2560, 1440) if index == 2 else (3840, 2160)
            color = 'red' if index == 2 else 'blue'
            Image.new('RGB', size, color).save(path)
            return SimpleNamespace(returncode=0)

        with patch.object(agent_computer_use, '_IS_WINDOWS', False), \
                patch.object(agent_computer_use, '_IS_MAC', True), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch('subprocess.run', side_effect=fake_run) as run:
            single, origin = agent_computer_use._grab(
                region={'x': -1280, 'y': 0, 'width': 1280, 'height': 720, 'display': 2})
            combined, combined_origin = agent_computer_use._grab(
                region={'x': -1280, 'y': 0, 'width': 3200, 'height': 1080, 'display': 0})
        self.assertEqual(single.size, (1280, 720))
        self.assertEqual(single.getpixel((10, 10)), (255, 0, 0))
        self.assertEqual(origin, [-1280, 0])
        self.assertEqual(combined.size, (3200, 1080))
        self.assertEqual(combined.getpixel((10, 10)), (255, 0, 0))
        self.assertEqual(combined.getpixel((1300, 10)), (0, 0, 255))
        self.assertEqual(combined_origin, [-1280, 0])
        self.assertEqual(run.call_count, 3)


class ComputerUseToolTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.workspace = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def test_catalog_exposes_new_drag_hover_annotation_and_question_controls(self):
        tools = {item['name']: item for item in agent_computer_use.TOOLS}
        for name in ('computer.drag', 'computer.hover', 'computer.annotate', 'computer.clear_annotations'):
            self.assertIn(name, tools)
        self.assertIn('question', tools['computer.screenshot']['inputSchema']['properties'])
        drag = tools['computer.drag']['inputSchema']
        self.assertEqual(drag['required'], ['from_x', 'from_y', 'to_x', 'to_y'])

    def test_prepare_annotate_normalizes_shapes_and_ttl(self):
        with patch.object(agent_computer_use, '_IS_WINDOWS', True), \
                patch.object(agent_computer_use, 'available', return_value=True), \
                patch.object(agent_computer_use, 'input_available', return_value=True), \
                patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            bindings, preview = agent_computer_use.prepare('computer.annotate', {
                'shapes': [{'type': 'box', 'x': 10, 'y': 20, 'width': 100, 'height': 50,
                            'color': 'cyan', 'label': '  Save   button '},
                           {'type': 'arrow', 'x': 10, 'y': 10, 'to_x': 300, 'to_y': 200}],
                'ttl_seconds': 15}, self.workspace)
        self.assertEqual(bindings['screen'], [1920, 1080])
        self.assertEqual(bindings['shapes'][0], {'type': 'box', 'x': 10, 'y': 20, 'width': 100,
                                                 'height': 50, 'color': 'cyan', 'label': 'Save button'})
        self.assertEqual(bindings['shapes'][1]['color'], 'pink')
        self.assertEqual(preview['ttl_seconds'], 15)
        self.assertIn('click-through', preview['warning'])

    def test_prepare_drag_and_hover_validate_coordinates(self):
        with patch.object(agent_computer_use, '_IS_WINDOWS', True), \
                patch.object(agent_computer_use, 'available', return_value=True), \
                patch.object(agent_computer_use, 'input_available', return_value=True), \
                patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            bindings, preview = agent_computer_use.prepare('computer.drag', {
                'from_x': 100, 'from_y': 200, 'to_x': 300, 'to_y': 400, 'duration_ms': 500}, self.workspace)
            self.assertEqual(bindings['screen'], [1920, 1080])
            self.assertEqual(preview['duration_ms'], 500)
            self.assertIn('released', preview['warning'])
            hover_bindings, hover_preview = agent_computer_use.prepare('computer.hover', {
                'x': 50, 'y': 60}, self.workspace)
            self.assertEqual(hover_bindings['screen'], [1920, 1080])
            self.assertEqual(hover_preview['dwell_ms'], 300)
            with self.assertRaises(ValueError):
                agent_computer_use.prepare('computer.drag', {
                    'from_x': 10, 'from_y': 10, 'to_x': 10, 'to_y': 10}, self.workspace)

    def test_execute_click_hover_drag_and_scroll_call_desktop_control(self):
        bindings = {'screen': [1920, 1080]}
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(desktop_control, 'click') as click, \
                patch.object(desktop_control, 'move_to') as move_to, \
                patch.object(desktop_control, 'drag') as drag, \
                patch.object(desktop_control, 'scroll') as scroll, \
                patch.object(computer_overlay, 'feedback_for') as feedback:
            clicked = agent_computer_use.execute('computer.click', {'x': 10, 'y': 20}, bindings, self.workspace)
            hovered = agent_computer_use.execute('computer.hover', {'x': 30, 'y': 40, 'dwell_ms': 0},
                                                 bindings, self.workspace)
            dragged = agent_computer_use.execute('computer.drag', {
                'from_x': 50, 'from_y': 60, 'to_x': 70, 'to_y': 80, 'duration_ms': 500},
                bindings, self.workspace)
            scrolled = agent_computer_use.execute('computer.scroll', {'direction': 'down', 'amount': 4},
                                                  bindings, self.workspace)
        click.assert_called_once_with(10, 20, 'left', 1)
        move_to.assert_called_once_with(30, 40, 0.14)
        drag.assert_called_once_with(50, 60, 70, 80, 'left', 0.5)
        scroll.assert_called_once_with('down', 4)
        self.assertEqual(clicked['clicked'], [10, 20])
        self.assertEqual(hovered['hovered'], [30, 40])
        self.assertEqual(dragged['dragged'], {'from': [50, 60], 'to': [70, 80]})
        self.assertEqual(scrolled['scrolled'], 'down')
        self.assertEqual(feedback.call_count, 3)

    def test_execute_annotate_and_clear_use_overlay_controller(self):
        bindings = {'screen': [1920, 1080],
                    'shapes': [{'type': 'pointer', 'x': 10, 'y': 20, 'color': 'pink', 'radius': 28}]}
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(computer_overlay.controller, 'show', return_value=1) as show, \
                patch.object(computer_overlay.controller, 'clear') as clear:
            drawn = agent_computer_use.execute('computer.annotate', {'shapes': bindings['shapes'],
                                                                      'ttl_seconds': 12}, bindings, self.workspace)
            cleared = agent_computer_use.execute('computer.clear_annotations', {}, bindings, self.workspace)
        show.assert_called_once_with(bindings['shapes'], 12)
        clear.assert_called_once_with()
        self.assertEqual(drawn['annotations'], 1)
        self.assertTrue(cleared['cleared'])

    def test_execute_refuses_changed_monitor_layout(self):
        bindings = {'screen': [1920, 1080]}
        with patch.object(agent_computer_use, 'screen_size', return_value=(1280, 720)), \
                patch.object(desktop_control, 'click') as click:
            with self.assertRaises(ValueError):
                agent_computer_use.execute('computer.click', {'x': 10, 'y': 20}, bindings, self.workspace)
        click.assert_not_called()

    def test_screenshot_for_step_only_returns_completed_png_inside_workspace(self):
        folder = self.workspace / 'computer-use'
        folder.mkdir()
        shot = folder / 'shot.png'
        Image.new('RGB', (10, 10), 'white').save(shot)
        run = {'workspace': str(self.workspace), 'steps': [
            {'id': 'step1', 'tool': 'computer.screenshot', 'status': 'completed', 'result': {'path': str(shot)}}]}
        self.assertEqual(agent_computer_use.screenshot_for_step(run, 'step1'), shot.resolve())
        self.assertIsNone(agent_computer_use.screenshot_for_step(run, 'missing'))
        pending = {'workspace': str(self.workspace), 'steps': [
            {'id': 'step1', 'tool': 'computer.screenshot', 'status': 'running', 'result': {'path': str(shot)}}]}
        self.assertIsNone(agent_computer_use.screenshot_for_step(pending, 'step1'))
        wrong_tool = {'workspace': str(self.workspace), 'steps': [
            {'id': 'step1', 'tool': 'files.read', 'status': 'completed', 'result': {'path': str(shot)}}]}
        self.assertIsNone(agent_computer_use.screenshot_for_step(wrong_tool, 'step1'))
        watched = {'workspace': str(self.workspace), 'steps': [
            {'id': 'step1', 'tool': 'computer.watch', 'status': 'completed', 'result': {'path': str(shot)}}]}
        self.assertEqual(agent_computer_use.screenshot_for_step(watched, 'step1'), shot.resolve())
        outside_folder = tempfile.TemporaryDirectory()
        try:
            outside = Path(outside_folder.name) / 'outside.png'
            Image.new('RGB', (10, 10), 'white').save(outside)
            escaped = {'workspace': str(self.workspace), 'steps': [
                {'id': 'step1', 'tool': 'computer.screenshot', 'status': 'completed',
                 'result': {'path': str(outside)}}]}
            self.assertIsNone(agent_computer_use.screenshot_for_step(escaped, 'step1'))
        finally:
            outside_folder.cleanup()
        not_png = folder / 'notes.txt'
        not_png.write_text('not an image')
        wrong_suffix = {'workspace': str(self.workspace), 'steps': [
            {'id': 'step1', 'tool': 'computer.screenshot', 'status': 'completed', 'result': {'path': str(not_png)}}]}
        self.assertIsNone(agent_computer_use.screenshot_for_step(wrong_suffix, 'step1'))


class OverlayTests(unittest.TestCase):
    def test_normalize_and_render_all_shape_kinds(self):
        shapes = computer_overlay.normalize_shapes([
            {'type': 'box', 'x': 40, 'y': 40, 'width': 120, 'height': 60, 'color': 'pink', 'label': 'Box'},
            {'type': 'ellipse', 'x': 220, 'y': 50, 'width': 100, 'height': 80, 'color': 'cyan'},
            {'type': 'arrow', 'x': 60, 'y': 200, 'to_x': 260, 'to_y': 260, 'color': 'yellow', 'label': 'Here'},
            {'type': 'pointer', 'x': 400, 'y': 180, 'radius': 30, 'color': 'green'},
            {'type': 'text', 'x': 450, 'y': 320, 'label': 'Hello', 'color': 'white'},
        ], (800, 600))
        self.assertEqual([shape['type'] for shape in shapes],
                         ['box', 'ellipse', 'arrow', 'pointer', 'text'])
        image = computer_overlay.render_annotations(shapes, 800, 600)
        self.assertEqual(image.mode, 'RGBA')
        self.assertEqual(image.size, (800, 600))
        self.assertIsNotNone(image.getbbox())
        self.assertGreater(image.getpixel((100, 40))[3], 0)
        self.assertGreater(image.getpixel((400, 180))[3], 0)
        self.assertGreater(image.getpixel((455, 330))[3], 0)

    def test_normalize_rejects_invalid_annotations(self):
        bad = [
            [{'type': 'star', 'x': 10, 'y': 10}],
            [{'type': 'box', 'x': 790, 'y': 10, 'width': 20, 'height': 20}],
            [{'type': 'arrow', 'x': 10, 'y': 10, 'to_x': 10, 'to_y': 10}],
            [{'type': 'text', 'x': 10, 'y': 10}],
            [{'type': 'pointer', 'x': 10, 'y': 10, 'color': 'orange'}],
            [{'type': 'pointer', 'x': True, 'y': 10}],
            [{'type': 'pointer', 'x': 10, 'y': 10}] * 13,
        ]
        for shapes in bad:
            with self.subTest(shapes=shapes[:1]):
                with self.assertRaises(ValueError):
                    computer_overlay.normalize_shapes(shapes, (800, 600))

    def test_premultiplied_bgra_order_and_alpha(self):
        image = Image.new('RGBA', (1, 1), (200, 100, 50, 128))
        data = computer_overlay._premultiplied(image)
        self.assertEqual(len(data), 4)
        blue, green, red, alpha = data
        self.assertEqual(alpha, 128)
        self.assertAlmostEqual(red, 100, delta=1)
        self.assertAlmostEqual(green, 50, delta=1)
        self.assertAlmostEqual(blue, 25, delta=1)

    def test_normalize_and_render_secondary_monitor_with_negative_origin(self):
        shapes = computer_overlay.normalize_shapes([
            {'type': 'pointer', 'x': -1000, 'y': 100, 'radius': 20, 'color': 'green'},
            {'type': 'box', 'x': -1280, 'y': 0, 'width': 100, 'height': 50, 'color': 'pink'},
        ], DISPLAYS)
        image = computer_overlay.render_annotations(shapes, 3200, 1080, origin=(-1280, 0))
        self.assertGreater(image.getpixel((280, 100))[3], 0)
        self.assertGreater(image.getpixel((50, 0))[3], 0)
        for bad in (
            {'type': 'pointer', 'x': -1300, 'y': 10},
            {'type': 'pointer', 'x': 1920, 'y': 10},
            {'type': 'box', 'x': 1900, 'y': 0, 'width': 50, 'height': 50},
        ):
            with self.assertRaises(ValueError):
                computer_overlay.normalize_shapes([bad], DISPLAYS)

    def test_mac_overlay_frame_and_availability(self):
        self.assertEqual(computer_overlay._appkit_frame(-1280, 0, 1280, 720, 1080),
                         (-1280, 360, 1280, 720))
        self.assertEqual(computer_overlay._appkit_frame(0, -700, 1280, 700, 1080),
                         (0, 1080, 1280, 700))
        with patch.object(computer_overlay, '_IS_WINDOWS', False), \
                patch.object(computer_overlay, '_IS_MAC', True), \
                patch.object(computer_overlay, '_mac_overlay_ready', return_value=True):
            self.assertTrue(computer_overlay.available())


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.workspace = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def test_catalog_exposes_watch_controls(self):
        tools = {item['name']: item for item in agent_computer_use.TOOLS}
        self.assertIn('computer.watch', tools)
        props = tools['computer.watch']['inputSchema']['properties']
        for name in ('seconds', 'interval_ms', 'monitor', 'question', 'path', 'window'):
            self.assertIn(name, props)
        self.assertEqual(props['seconds']['maximum'], 30)
        self.assertEqual(props['interval_ms']['minimum'], 100)
        self.assertEqual(props['interval_ms']['maximum'], 2000)

    def test_frame_difference_ignores_identical_frames_and_spots_full_change(self):
        white = Image.new('RGB', (120, 80), 'white')
        black = Image.new('RGB', (120, 80), 'black')
        self.assertEqual(agent_computer_use.frame_difference(white, white), 0.0)
        self.assertGreater(agent_computer_use.frame_difference(white, black), 0.5)

    def test_watch_capture_returns_early_when_screen_changes(self):
        clock = [0.0]
        frames = [Image.new('RGB', (120, 80), 'white'),
                  Image.new('RGB', (120, 80), 'white'),
                  Image.new('RGB', (120, 80), 'black')]

        def grab():
            return frames.pop(0), [0, 0]

        def sleep(seconds):
            clock[0] += seconds

        image, origin, changed, checked, elapsed = agent_computer_use._watch_capture(
            grab, 2.0, 0.5, clock=lambda: clock[0], sleep=sleep)
        self.assertTrue(changed)
        self.assertEqual(checked, 3)
        self.assertEqual(elapsed, 1.0)
        self.assertEqual(image.getpixel((10, 10)), (0, 0, 0))
        self.assertEqual(origin, [0, 0])

    def test_watch_capture_times_out_with_latest_frame(self):
        clock = [0.0]
        frames = [Image.new('RGB', (120, 80), 'white') for _ in range(6)]
        calls = []

        def grab():
            calls.append(1)
            return frames[min(len(calls) - 1, len(frames) - 1)], [0, 0]

        def sleep(seconds):
            clock[0] += seconds

        image, origin, changed, checked, elapsed = agent_computer_use._watch_capture(
            grab, 1.0, 0.4, clock=lambda: clock[0], sleep=sleep)
        self.assertFalse(changed)
        self.assertEqual(checked, 4)
        self.assertEqual(elapsed, 1.0)
        self.assertEqual(image.getpixel((10, 10)), (255, 255, 255))

    def test_prepare_watch_binds_capture_and_interval(self):
        with patch.object(agent_computer_use, 'available', return_value=True), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            bindings, preview = agent_computer_use.prepare(
                'computer.watch', {'seconds': 5, 'interval_ms': 300, 'monitor': 1,
                                   'question': '  Did   it finish? '}, self.workspace)
        self.assertEqual(bindings['monitor'], 1)
        self.assertEqual(bindings['region'], {'x': 0, 'y': 0, 'width': 1920, 'height': 1080,
                                              'display': 1})
        self.assertEqual(bindings['displays'], DISPLAYS)
        self.assertEqual(preview['seconds'], 5)
        self.assertEqual(preview['interval_ms'], 300)
        self.assertEqual(preview['question'], 'Did it finish?')
        self.assertIn('up to 5 seconds', preview['warning'])
        self.assertEqual(bindings['watch'], {'seconds': 5, 'interval_ms': 300})

    def test_execute_watch_saves_latest_frame_and_reports_change(self):
        path = self.workspace / 'watch.png'
        region = {'x': -1280, 'y': 0, 'width': 1280, 'height': 720, 'display': 2}
        bindings = {'screen': [1920, 1080], 'displays': DISPLAYS, 'screenshot': str(path),
                    'monitor': 2, 'region': region, 'watch': {'seconds': 5, 'interval_ms': 300}}
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch.object(agent_computer_use, '_watch_capture',
                             return_value=(Image.new('RGB', (1280, 720), 'white'),
                                           [-1280, 0], True, 4, 0.9)) as watch:
            result = agent_computer_use.execute('computer.watch', {'seconds': 5},
                                                bindings, self.workspace)
        self.assertTrue(result['changed'])
        self.assertEqual(result['frames_checked'], 4)
        self.assertEqual(result['waited_seconds'], 0.9)
        self.assertEqual(result['origin'], [-1280, 0])
        self.assertEqual(result['displays'], DISPLAYS)
        self.assertTrue(Path(result['path']).is_file())
        self.assertEqual(watch.call_args.args[1:], (5, 0.3))

    def test_execute_watch_refuses_file_that_appeared_after_review(self):
        path = self.workspace / 'watch.png'
        Image.new('RGB', (80, 60)).save(path)
        bindings = {'screen': [1920, 1080], 'displays': DISPLAYS, 'screenshot': str(path),
                    'watch': {'seconds': 5, 'interval_ms': 300}}
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(agent_computer_use, 'displays', return_value=DISPLAYS), \
                patch.object(agent_computer_use, '_watch_capture') as watch:
            with self.assertRaises(ValueError):
                agent_computer_use.execute('computer.watch', {}, bindings, self.workspace)
        watch.assert_not_called()


class FakeVisionModel:
    provider = 'ollama'
    model = 'fake-vision'
    base_url = 'http://127.0.0.1:11434'

    def _request_raw(self, *args, **kwargs):
        raise AssertionError('not called by this test')


class RuntimeScreenshotQuestionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.workspace = self.root / 'workspace'
        self.workspace.mkdir()
        self.runtime = agent_runtime.AgentRuntime(Connections(self.root / 'connections.json'))
        self.run = self.runtime.new_run('read the screen', str(self.workspace))
        self.run_id = self.run['id']
        self.internal = self.runtime.runs[self.run_id]
        self.runtime.planners[self.run_id] = FakeVisionModel()

    def tearDown(self):
        self.folder.cleanup()

    def test_desktop_visible_math(self):
        import agent_desktop_workflow as wf
        with tempfile.TemporaryDirectory() as d:
            p=Path(d,'items.txt')
            p.write_text('Score\nNorth 7\nWest 13')
            source=wf.document(d,p.name)
            stats=wf.visible_statistics('1 North 7\n2 West 13',source)
            self.assertEqual(stats['shares']['West'],'65.00%')
            self.assertEqual(stats['total'],'20')
            with self.assertRaises(ValueError):
                wf.visible_statistics('North 7\nWest 14',source)
            p.write_text('new')
            with self.assertRaises(ValueError):
                wf.visible_statistics('North 7\nWest 13',source)

    def test_launch_only_passive_workspace_files(self):
        import agent_desktop_workflow as wf
        with tempfile.TemporaryDirectory() as d:
            Path(d,'data.csv').write_text('name,value\nrow,=SUM(1)')
            for name in ('data.csv','../other.txt','task.cmd','--flags.txt'):
                with self.assertRaises(ValueError):
                    wf.document(d,name)

    def test_launch_uses_discovered_app_and_preserves_order(self):
        import agent_desktop_workflow as wf
        with patch.object(wf,'installed',return_value=sys.executable):
            jobs=wf.launch_plan('Use desktop: Open Sample One, inspect; start Sample Two, compare results. Save a report.', '.')
            self.assertEqual([x['app'] for x,_ in jobs],['Sample One','Sample Two'])
            self.assertEqual(jobs[-1][1],'compare results')

    def test_aggregate_is_not_last_subtotal(self):
        import agent_desktop_workflow as wf
        data=dict(total='11',document_totals={'First':'27','Second':'11'},combined_total='38')
        self.assertEqual(wf.total_answer('read the invoice total',data),'Total = 11')
        self.assertIn('Combined total = 38',wf.total_answer('rank the totals and compute the combined total',data))
        self.assertIsNone(wf.total_answer('read total and list exceptions',data))
        data['document_totals']={'Second':'11'}
        with self.assertRaises(ValueError):
            wf.total_answer('compare the combined total',data)

    def test_mode_candidates_use_observed_state(self):
        import agent_desktop_workflow as wf
        controls={'One':'checked','Two':'unchecked','Three':'unchecked','Menu':''}
        self.assertEqual(set(wf.candidates('get ready to inspect',controls)),{'One','Two','Three'})
        self.assertEqual(wf.candidates('inspect the menu',controls),controls)

    def test_blank_draft_checks_new_selection_even_with_duplicate_titles(self):
        import agent_desktop_workflow as wf
        row={'title':'Sample','handle':32,'focused':True}
        run={'goal':'Use desktop: Sample: create another empty draft','workspace':'test'}
        bindings=dict(run,displays=[],jobs=[([32,'Sample',1,1],'create another empty draft')])
        def observe(item,tabs=None,navigation=None):
            if tabs is not None:
                tabs[(1,)]=not clicked.called
                if clicked.called:
                    tabs[(2,)]=True
            return {'Add':''},['0 characters']
        with patch.object(wf.ui,'displays',return_value=[]), patch.object(wf,'check_window',return_value=row), patch.object(wf.ui,'_focus'), patch.object(wf.ui,'windows',return_value=[row]), patch.object(wf.ui,'_click_control') as clicked, patch.object(wf,'observe',side_effect=observe), patch.object(wf,'choose',return_value='Add'), patch.object(wf.time,'sleep'):
            result=wf.execute(run,bindings,SimpleNamespace(),lambda:False)
            self.assertTrue(result['ok'],result)
            clicked.assert_called_once()

    def test_desktop_state_verification(self):
        import agent_desktop_workflow as wf
        self.assertEqual(wf.toggle_goal('hide extra fields','unchecked'),'unchecked')
        self.assertEqual(wf.toggle_goal('enable the filter','unchecked'),'checked')
        self.assertIsNone(wf.toggle_goal('hide extra fields','selected'))
        self.assertEqual(wf.calculation('37+48=')[1],85)

    def test_desktop_window_scope(self):
        import agent_desktop_workflow as wf
        for title in ('Windows Security','Sakura approval','Terminal'):
            with self.assertRaises(ValueError):
                wf.plan_windows('Use desktop: '+title+': browse',[dict(title=title,handle=1)])
        self.assertTrue(wf.RISK.search('Delete account'))
        self.assertTrue(wf.RISK.search('Send now'))

    def test_desktop_formula_rejects_incomplete_and_wrong_display(self):
        import agent_desktop_workflow as wf
        formula,value=wf.calculation('12*8+5')
        self.assertEqual(formula,'12*8+5')
        self.assertEqual(wf.verify_result('Display is 101',value),'101')
        with self.assertRaises(ValueError):wf.verify_result('Display is 0',value)
        for text in ('', '4', '4+', '4;exit()', '9'*100+'-2'):
            with self.assertRaises(ValueError):wf.calculation(text)

    def test_condition_uses_observation_not_operands(self):
        from agent_desktop_workflow import resolve_condition
        task='If each gets more than 20, use A, otherwise use B.'
        self.assertEqual(resolve_condition(task,['Calculator: 144/6 = 24']),'use A.')
        self.assertEqual(resolve_condition(task,['Calculator: 120/6 = 20']),'use B.')
        self.assertEqual(resolve_condition(task,['Calculator: 90/6 = 15']),'use B.')
        with self.assertRaises(ValueError):resolve_condition(task,[])

    def test_desktop_requires_explicit_scoped_auto(self):
        import agent_desktop_workflow as wf
        self.assertFalse(wf.targets('Discuss Calculator'))
        goal='Use desktop: Calculate in Calculator and report in Notepad'
        self.assertTrue(wf.targets(goal))
        windows=[dict(title='Draft - Sample App',handle=1),dict(title='Second App',handle=2)]
        tasks=wf.plan_windows('Use desktop: Sample App: inspect; Second App: browse',windows)
        self.assertEqual([t[1] for t in tasks],['inspect','browse'])
        with self.assertRaises(ValueError):
            wf.plan_windows('Use desktop: Sample App: inspect',windows+[dict(title='Other - Sample App',handle=3)])
        self.internal.update(goal=goal,approval_mode='balanced',auto_continue=True)
        action=dict(tool=wf.TOOL,run_id=self.run_id,bindings=dict(goal=goal))
        self.assertTrue(self.runtime._auto_allowed(action))
        for key,value in [('approval_mode','ask'),('phone_task',True),('read_only',True),('auto_continue',False),('goal','other')]:
            from unittest import mock
            with mock.patch.dict(self.internal,{key:value}):
                self.assertFalse(self.runtime._auto_allowed(action))

    def test_desktop_request_requires_exact_intent(self):
        match = agent_computer_use.single_request
        self.assertEqual(match('Please list open windows.'), 'computer.windows')
        self.assertEqual(match('Can you take a screenshot?'), 'computer.screenshot')
        for goal in ('Do not take a screenshot', 'List open windows then click Send',
                     'Take a screenshot of another window', 'How do I take a screenshot?'):
            self.assertIsNone(match(goal))

    def test_desktop_shortcut_still_proposes_for_review(self):
        self.internal['goal'] = 'List open windows'
        with patch.object(agent_computer_use, 'available', return_value=True), patch.object(
                agent_computer_use, 'windows', side_effect=AssertionError('unapproved read')):
            result = self.runtime._plan_once(self.run_id, FakeVisionModel())
        self.assertEqual(result['status'], 'awaiting_approval')
        self.assertEqual(result['steps'][-1]['tool'], 'computer.windows')

    def test_exact_window_list_finishes_only_after_review(self):
        self.internal['goal'] = 'List open windows'
        self.internal['steps'] = [dict(tool='computer.windows', status='completed', arguments={},
            result=dict(ok=True, windows=[dict(handle=42, title='Pad')]))]
        with patch.object(self.runtime, '_verify_completion', return_value={'verified':True}) as review:
            result = self.runtime._plan_once(self.run_id, FakeVisionModel())
        review.assert_called_once()
        self.assertEqual(result['status'], 'completed')
        self.assertIn('Pad',result['summary'])

    def test_window_list_cannot_complete_followups_or_failed_steps(self):
        step = dict(tool='computer.windows',status='failed',result=dict(ok=True,windows=[]))
        run = dict(goal='List open windows', steps=[step])
        self.assertIsNone(self.runtime._desktop_answer(run))
        step['status']='completed'
        self.assertIsNone(self.runtime._desktop_answer(dict(run,companion_request='Now focus the editor')))
        self.assertIsNone(self.runtime._desktop_answer(dict(run,goal='List open windows and focus the editor')))

    def test_screenshot_reading_gets_answer_and_review_without_another_capture(self):
        self.internal['goal']='What code is on the window?'
        self.internal['steps']=[dict(tool='computer.screenshot',status='completed',arguments={},
            result=dict(ok=True,reading='PEAR 472',question='What code?'))]
        with patch.object(FakeVisionModel,'_request_raw',side_effect=[
                '{"done":true,"summary":"PEAR 472"}','{"verified":true,"reason":"matches"}']) as raw:
            result=self.runtime._plan_once(self.run_id,FakeVisionModel())
        self.assertEqual(raw.call_count,2)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['summary'],'PEAR 472')

    def test_completed_focus_reports_title_after_verification(self):
        self.internal['goal']='Focus Editor and report its title'
        self.internal['verification_feedback']='The step for computer.focus was not accepted: The last focus already succeeded.'
        self.internal['steps']=[dict(tool='computer.focus',status='completed',arguments={'handle':42},
            result=dict(ok=True,focused=42,title='Editor'))]
        with patch.object(FakeVisionModel,'_request_raw',side_effect=[
                '{"done":true,"summary":"Focused Editor"}','{"verified":true,"reason":"matches"}']):
            result=self.runtime._plan_once(self.run_id,FakeVisionModel())
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['summary'],'Focused Editor')

    def test_named_click_is_limited_to_one_explicit_action(self):
        with patch.object(agent_computer_use,'_IS_WINDOWS',True):
            self.assertEqual(agent_computer_use.control_request('Click View in Paint'),dict(label='View',window_title='Paint'))
            for text in ('Click View in Paint then close it','Do not click View in Paint','Click Save in Paint and exit'):
                self.assertIsNone(agent_computer_use.control_request(text))
        self.assertFalse(self.runtime._auto_allowed({'tool':'computer.click_control'}))

    def test_visual_target_requires_consistent_local_choice(self):
        resolve=agent_computer_use._resolve_selection
        choices={'1':'Option A','2':'Option B'}
        self.assertEqual(resolve('{"id":2,"label":"Option B"}',choices),'Option B')
        self.assertEqual(resolve('{"choice":"2: Option B"}',choices),'Option B')
        for answer in ('0: NONE','2: Option A','3: Option B','Option A'):
            with self.assertRaises(ValueError):
                resolve('{"choice":"'+answer+'"}',choices)
        for bad in ('{"id":1,"label":"Option B"}','{"id":true,"label":"Option A"}','{"id":0}','[]','guess'):
            with self.assertRaises(ValueError):
                resolve(bad,choices)
        self.assertFalse(self.runtime._auto_allowed({'tool':'computer.find_control'}))

    def test_desktop_goal_precedes_old_webpage_followup(self):
        from teacher_agent_chat import TeacherAgentChat
        bridge=TeacherAgentChat(self.runtime)
        with patch.object(agent_computer_use,'_IS_WINDOWS',True), patch.object(
                bridge.controls,'handle',side_effect=AssertionError('wrong route')):
            result=bridge.handle('In Editor, click the button to find text',
                dict(conversation_mode='teacher',computer_control_enabled=False),FakeVisionModel(),{})
        self.assertIn('Computer control is off',result['reply'])

    def test_control_ambiguity_never_picks_first_window(self):
        rows=[dict(handle=i,title=f'{i} - Editor') for i in (1,2)]
        with patch.object(agent_computer_use,'windows',return_value=rows):
            with self.assertRaises(ValueError):
                agent_computer_use._named_window('Editor')
            self.assertEqual(agent_computer_use._named_window('2 - Editor')['handle'],2)

    def test_control_rechecks_owner_before_press(self):
        row=dict(handle=1,title='Editor',focused=True)
        with patch.object(agent_computer_use,'_named_window',return_value=row), patch.object(
                agent_computer_use,'_focus'), patch.object(agent_computer_use,'_find_control',return_value=(10,20)), patch.object(
                desktop_control,'_root_under',side_effect=[1,2]), patch.object(desktop_control,'move_to'), patch.object(
                agent_computer_use,'_reviewed_frame',return_value=(None,None)), patch.object(desktop_control,'click') as click:
            with self.assertRaises(ValueError):
                agent_computer_use._click_control(dict(window_title='Editor',label='File'),dict(handle=1,focus_title='Editor'))
            click.assert_not_called()

    def test_capture_rejects_moved_window(self):
        area = dict(handle=1, title='Editor', x=0, y=0, width=500, height=600)
        with patch.object(agent_computer_use,'windows',return_value=[dict(area,x=200)]), patch.object(
                agent_computer_use,'_grab') as grab, self.assertRaises(ValueError):
            agent_computer_use._reviewed_frame(area,None)
        grab.assert_not_called()

    def test_capture_discards_frame_if_window_changes_during_grab(self):
        area = dict(handle=1, title='Editor', x=0, y=0, width=500, height=600)
        with patch.object(agent_computer_use, 'windows', side_effect=[[area], []]), patch.object(
                agent_computer_use, '_grab') as grab, self.assertRaises(ValueError):
            agent_computer_use._reviewed_frame(area, None)
        grab.assert_called_once()

    def test_no_delay_when_window_focused(self):
        from unittest.mock import Mock
        user=Mock()
        user.IsIconic.return_value=False
        user.GetForegroundWindow.return_value=5
        with patch.object(agent_computer_use,'_IS_MAC',False),patch.object(agent_computer_use,'_IS_WINDOWS',True),patch.object(
                agent_computer_use,'_windows_user32',return_value=user),patch.object(agent_computer_use.time,'sleep') as sleep:
            self.assertEqual(agent_computer_use._focus(5),5)
        sleep.assert_not_called()
        user.SetForegroundWindow.assert_not_called()

    def test_window_change_stops_typing(self):
        row=dict(handle=4,title='Editor',focused=True)
        with patch.object(agent_computer_use,'windows',side_effect=[[row],[dict(row,focused=False)]]), patch.object(
                desktop_control,'type_text') as send, self.assertRaisesRegex(ValueError,'400'):
            agent_computer_use.execute('computer.type',{'text':'a'*405},{'input_window':dict(row,refocus=False)},self.workspace)
        send.assert_called_once_with('a'*400)

    def test_watch_detects_local_popup_but_ignores_caret(self):
        frame=Image.new('RGB',(1920,1080),'white')
        baseline=agent_computer_use._thumbnail(frame)
        frame.paste('black',(300,200,302,222))
        self.assertFalse(agent_computer_use._changed(baseline,frame))
        frame.paste('black',(480,360,560,420))
        self.assertTrue(agent_computer_use._changed(baseline,frame))

    def test_frame_encoding_preserves_pixels_and_refuses_overwrite(self):
        frame=Image.new('RGB',(500,250),'green')
        path=self.workspace/'shot.png'
        self.assertEqual(agent_computer_use._save_frame(frame,path),path.stat().st_size)
        with self.assertRaises(ValueError):
            agent_computer_use._save_frame(Image.new('RGB',frame.size,'red'),path)
        with Image.open(path) as restored:
            self.assertEqual(frame.tobytes(),restored.tobytes())

    def test_marker_does_not_authorize_input_or_capture(self):
        self.internal['goal']='Draw one temporary cyan pointer at x 510 y 300 for 10 seconds.'
        for tool in ('computer.click','computer.drag','computer.screenshot','computer.type','shell.run'):
            with self.assertRaisesRegex(ValueError,'Visual marker only'):
                self.runtime._prepare(self.internal,tool,{})

    def test_no_click_blocks_click_even_for_other_tasks(self):
        self.internal['goal']='Find the window. Do not click.'
        with self.assertRaisesRegex(ValueError,'forbids mouse clicks'):
            self.runtime._prepare(self.internal,'computer.click',{'x':1,'y':1})
        self.assertFalse(agent_runtime.annotation_only('Click on the box.'))

    def test_prepare_with_question_binds_planner_and_cloud_disclosure(self):
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            action = self.runtime._prepare(self.internal, 'computer.screenshot',
                                           {'question': '  What   is shown? '})
        self.assertEqual(action['arguments']['question'], 'What is shown?')
        self.assertEqual(action['bindings']['planner'], agent_runtime.planner_identity(FakeVisionModel()))
        self.assertIn('stays on this PC', action['preview']['warning'])
        self.assertIn('not verified fact', action['preview']['warning'])
        self.assertEqual(action['preview']['question'], 'What is shown?')

        class CloudModel(FakeVisionModel):
            provider = 'openai'
            model = 'gpt-vision'
            base_url = 'https://api.example.com/v1'
            cloud_model = 'gpt-vision'
            cloud_endpoint = 'https://api.example.com/v1'

        self.runtime.planners[self.run_id] = CloudModel()
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            cloud_action = self.runtime._prepare(self.internal, 'computer.screenshot',
                                                 {'path': 'second.png', 'question': 'Read the text'})
        self.assertIn('sent to https://api.example.com/v1', cloud_action['preview']['warning'])

    def test_screenshot_without_question_does_not_require_planner_or_bind_it(self):
        self.runtime.planners.pop(self.run_id, None)
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            action = self.runtime._prepare(self.internal, 'computer.screenshot', {})
        self.assertNotIn('planner', action['bindings'])
        self.assertNotIn('question', action['preview'])

    def test_execute_screenshot_question_returns_reading_with_png(self):
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            action = self.runtime._prepare(self.internal, 'computer.screenshot',
                                           {'question': 'What is visible?'})
        reading = {'ok': True, 'question': 'What is visible?', 'reading': 'A white test screen.',
                   'truncated': False, 'note': 'A model description of pixels, not verified fact.'}
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(agent_computer_use, '_grab', return_value=(Image.new('RGB', (80, 60), 'white'), [0, 0])), \
                patch.object(agent_vision, 'analyze', return_value=reading) as analyze:
            result = self.runtime._execute(action, self.internal)
        self.assertTrue(result['ok'])
        self.assertTrue(Path(result['path']).is_file())
        self.assertEqual(result['reading'], 'A white test screen.')
        self.assertFalse(result['reading_truncated'])
        self.assertEqual(result['question'], 'What is visible?')
        analyze.assert_called_once()
        self.assertEqual(analyze.call_args.args[2], 'What is visible?')
        self.assertIs(analyze.call_args.args[1], self.runtime.planners[self.run_id])

    def test_execute_screenshot_refuses_changed_vision_model(self):
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            action = self.runtime._prepare(self.internal, 'computer.screenshot',
                                           {'question': 'Read it'})

        class OtherModel(FakeVisionModel):
            model = 'different-model'

        self.runtime.planners[self.run_id] = OtherModel()
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(agent_computer_use, '_grab', return_value=(Image.new('RGB', (80, 60), 'white'), [0, 0])), \
                patch.object(agent_vision, 'analyze') as analyze:
            result = self.runtime._execute(action, self.internal)
        self.assertTrue(result['ok'])
        self.assertIn('vision_error', result)
        self.assertNotIn('reading', result)
        analyze.assert_not_called()

    def test_prepare_watch_question_binds_planner_and_disclosure(self):
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            action = self.runtime._prepare(self.internal, 'computer.watch',
                                           {'question': '  What   changed? ', 'seconds': 4})
        self.assertEqual(action['arguments']['question'], 'What changed?')
        self.assertEqual(action['bindings']['planner'], agent_runtime.planner_identity(FakeVisionModel()))
        self.assertEqual(action['preview']['question'], 'What changed?')
        self.assertIn('not verified fact', action['preview']['warning'])

    def test_execute_watch_question_returns_reading_with_png(self):
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)):
            action = self.runtime._prepare(self.internal, 'computer.watch',
                                           {'question': 'What is visible after the wait?',
                                            'seconds': 3})
        reading = {'ok': True, 'question': 'What is visible after the wait?',
                   'reading': 'A progress bar moved.', 'truncated': False,
                   'note': 'A model description of pixels, not verified fact.'}
        with patch.object(agent_computer_use, 'screen_size', return_value=(1920, 1080)), \
                patch.object(agent_computer_use, '_watch_capture',
                             return_value=(Image.new('RGB', (80, 60), 'white'), [0, 0],
                                           True, 2, 0.5)), \
                patch.object(agent_vision, 'analyze', return_value=reading) as analyze:
            result = self.runtime._execute(action, self.internal)
        self.assertTrue(result['ok'])
        self.assertTrue(result['changed'])
        self.assertEqual(result['reading'], 'A progress bar moved.')
        self.assertEqual(result['question'], 'What is visible after the wait?')
        analyze.assert_called_once()
        self.assertEqual(analyze.call_args.args[2], 'What is visible after the wait?')


if __name__ == '__main__':
    unittest.main()
