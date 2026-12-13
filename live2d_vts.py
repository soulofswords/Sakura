"""Carry VTube Studio's per-model setup (.vtube.json) into Sakura's Live2D viewer."""

from __future__ import annotations

import json
import re
import statistics
from pathlib import Path

ANIMATION_ACTIONS = ('TriggerAnimation', 'StartAnimation')
EXPRESSION_ACTIONS = ('ToggleExpression', 'SetExpression', 'Set/UnsetExpression')

# VTube Studio names its inputs after its own virtual signals. These are the Cubism
# parameters Sakura drives from live2d-viewer.js; rows for any other input are read
# and reported but cannot move the model, because Sakura does not animate them.
HEAD_AXES = {'ParamAngleX': 'X', 'ParamAngleY': 'Y', 'ParamAngleZ': 'Z'}

# VTube Studio's hand-tracking channels. A model opts in by naming a Live2D parameter for one of
# these inputs; the two-channel rigs in this library use Chinese parameter names (left/right hand).
HAND_INPUTS = {
    'HandLeftFound': ('L', 'found'), 'HandLeftPositionX': ('L', 'x'), 'HandLeftAngleZ': ('L', 'z'),
    'HandRightFound': ('R', 'found'), 'HandRightPositionX': ('R', 'x'), 'HandRightAngleZ': ('R', 'z'),
}

INPUT_PARAMETERS = {
    'FaceAngleX': 'ParamAngleX', 'FaceAngleY': 'ParamAngleY', 'FaceAngleZ': 'ParamAngleZ',
    'EyeOpenLeft': 'ParamEyeLOpen', 'EyeOpenRight': 'ParamEyeROpen',
    'EyeRightX': 'ParamEyeBallX', 'EyeRightY': 'ParamEyeBallY',
    'MouthOpen': 'ParamMouthOpenY', 'MouthSmile': 'ParamMouthForm',
    'MouthX': 'ParamMouthX', 'CheekPuff': 'ParamCheek', 'TongueOut': 'ParamTongueOut',
}

# Sakura refits every model to the viewport, so only the difference between the
# user's VTS scales carries information. Those numbers span 0.7x-3.2x on this
# library, which is more than a framing difference should be, so the ratio to the
# library median is square-root damped and clamped before it reaches fit().
SCALE_LIMITS = (0.7, 1.6)
VTS_CANVAS_HEIGHT = 1080.0


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def load_vtube_configs(model_file: Path) -> list[dict]:
    """Return every readable .vtube.json object stored next to a model3.json."""
    root = Path(model_file).resolve().parent
    configs = []
    for path in sorted(root.glob('*.vtube.json')):
        data = _read_json(path)
        if isinstance(data, dict):
            configs.append(data)
    return configs


def _relative_file(root: Path, reference: object) -> str | None:
    """Resolve a model3.json/sidecar file reference, refusing anything outside root."""
    if not isinstance(reference, str) or not reference.strip():
        return None
    candidate = (root / reference).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate.relative_to(root).as_posix()


def discover_live2d_animations(model_file: Path) -> list[dict[str, str]]:
    """Return playable motion files, including ones VTube Studio keeps unreferenced."""
    model_file = Path(model_file).resolve()
    root = model_file.parent
    settings = _read_json(model_file)
    if not isinstance(settings, dict):
        return []
    references = settings.get('FileReferences')
    references = references if isinstance(references, dict) else {}

    found: dict[str, dict[str, str]] = {}
    groups = references.get('Motions')
    if isinstance(groups, dict):
        for entries in groups.values():
            for entry in entries if isinstance(entries, list) else []:
                file = _relative_file(root, entry.get('File') if isinstance(entry, dict) else None)
                if file:
                    found.setdefault(file, {'Name': ''})
    for config in load_vtube_configs(model_file):
        for hotkey in config.get('Hotkeys') if isinstance(config.get('Hotkeys'), list) else []:
            if not isinstance(hotkey, dict) or hotkey.get('Action') not in ANIMATION_ACTIONS:
                continue
            file = _relative_file(root, hotkey.get('File'))
            name = hotkey.get('Name')
            if file:
                entry = found.setdefault(file, {'Name': ''})
                if isinstance(name, str) and name.strip():
                    entry['Name'] = name.strip()
    for candidate in sorted(root.rglob('*.motion3.json')):
        file = candidate.relative_to(root).as_posix()
        if _relative_file(root, file):
            found.setdefault(file, {'Name': ''})

    animations = []
    used = set()
    for file, entry in found.items():
        label = entry['Name'] or Path(file).name.removesuffix('.motion3.json')
        if label in used:
            label = f'{label} ({Path(file).name.removesuffix(".motion3.json")})'
            step = 2
            while label in used:
                label = f'{label[:-1]}{step})'
                step += 1
        used.add(label)
        animations.append({'Name': label, 'File': file})
    return animations


def library_scale_reference(library: Path) -> float | None:
    """Median VTube Studio model scale across the library, or None when unrecorded."""
    scales = []
    for path in sorted(Path(library).rglob('*.vtube.json')):
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        scale = data.get('SavedModelPosition', {}).get('Scale')
        value = scale.get('x') if isinstance(scale, dict) else None
        if isinstance(value, (int, float)) and value > 0:
            scales.append(float(value))
    return statistics.median(scales) if scales else None


def _hotkey_code(triggers: object) -> str | None:
    if not isinstance(triggers, dict):
        return None
    modifiers = set()
    codes = []
    aliases = {'control': 'Ctrl', 'ctrl': 'Ctrl', 'alt': 'Alt', 'shift': 'Shift', 'command': 'Meta', 'win': 'Meta'}
    named = {'Space': 'Space', 'Enter': 'Enter', 'Return': 'Enter', 'Escape': 'Escape', 'Tab': 'Tab', 'Backspace': 'Backspace', 'Delete': 'Delete', 'Insert': 'Insert', 'Home': 'Home', 'End': 'End', 'PageUp': 'PageUp', 'PageDown': 'PageDown', 'Left': 'ArrowLeft', 'Right': 'ArrowRight', 'Up': 'ArrowUp', 'Down': 'ArrowDown'}
    for slot in ('Trigger1', 'Trigger2', 'Trigger3'):
        key = str(triggers.get(slot) or '')
        if not key or key in ('None', 'Unset'):
            continue
        if key.lower() in aliases:
            modifiers.add(aliases[key.lower()])
        elif re.fullmatch(r'N[0-9]', key):
            codes.append('Digit' + key[1])
        elif re.fullmatch(r'[A-Z]', key):
            codes.append('Key' + key)
        elif re.fullmatch(r'F(?:[1-9]|1[0-9]|2[0-4])', key):
            codes.append(key)
        elif key in named:
            codes.append(named[key])
        else:
            return None
    if len(codes) != 1:
        return None
    return '+'.join([value for value in ('Ctrl', 'Alt', 'Shift', 'Meta') if value in modifiers] + codes)


def _motion_group(reference: object) -> str:
    """VTube Studio names a looping clip by its file; Sakura groups motions by that file name."""
    if not isinstance(reference, str) or not reference.strip():
        return ''
    return Path(reference.replace(chr(92), '/')).name.removesuffix('.motion3.json')


def port_vtube_settings(model_file: Path, reference_scale: float | None = None) -> dict:
    """Translate the sidecar into the framing and tracking values Sakura can apply.

    A VTube Studio row has both an input (FaceAngleX) and the Live2D parameter it actually
    drives (OutputLive2D). Models like DeepSeek's rig use AngleX/PositionX instead of the usual
    ParamAngleX, so the output parameter must travel with the gain, or the viewer writes a
    parameter the artwork ignores and the head never moves.
    """
    configs = load_vtube_configs(model_file)
    ported: dict = {'params': {}, 'scale': 1.0, 'offset': [0.0, 0.0], 'head': {}, 'body': {}, 'hands': {}, 'mappings': [], 'idle': '', 'lost': '', 'hotkeysFromFile': bool(configs) or any(Path(model_file).parent.glob('*.vtube.json')), 'hotkeys': []}
    root = Path(model_file).resolve().parent
    shortcut_files: dict[str, list[str]] = {}
    for pattern in ('*.exp3.json', '*.motion3.json'):
        for path in root.rglob(pattern):
            relative = _relative_file(root, path.relative_to(root).as_posix())
            if relative:
                shortcut_files.setdefault(path.name.casefold(), []).append(relative)
    head_candidates: dict[str, list[str]] = {}
    for config in configs:
        hotkeys = config.get('Hotkeys')
        for hotkey in hotkeys[:1000] if isinstance(hotkeys, list) else []:
            if not isinstance(hotkey, dict):
                continue
            action = hotkey.get('Action')
            if action == 'RemoveAllExpressions':
                ported['hotkeys'].append({'kind': 'action', 'action': action, 'name': str(hotkey.get('Name') or '')[:200], 'hotkey': _hotkey_code(hotkey.get('Triggers'))})
                continue
            if action not in ANIMATION_ACTIONS + EXPRESSION_ACTIONS:
                continue
            reference = hotkey.get('File')
            file = _relative_file(root, reference)
            folder = hotkey.get('Folder')
            if not file and isinstance(folder, str) and isinstance(reference, str):
                file = _relative_file(root, folder.replace(chr(92), '/') + '/' + reference.replace(chr(92), '/')) if folder else None
            if not file and isinstance(reference, str) and '..' not in Path(reference.replace(chr(92), '/')).parts and not Path(reference).is_absolute():
                matches = shortcut_files.get(Path(reference.replace(chr(92), '/')).name.casefold(), [])
                if len(matches) == 1:
                    file = matches[0]
            if file:
                ported['hotkeys'].append({'kind': 'motion' if action in ANIMATION_ACTIONS else 'expression', 'file': file, 'name': str(hotkey.get('Name') or '')[:200], 'hotkey': _hotkey_code(hotkey.get('Triggers'))})
        references = config.get('FileReferences') if isinstance(config.get('FileReferences'), dict) else {}
        ported['idle'] = ported['idle'] or _motion_group(references.get('IdleAnimation'))
        ported['lost'] = ported['lost'] or _motion_group(references.get('IdleAnimationWhenTrackingLost'))
        position = config.get('SavedModelPosition')
        position = position if isinstance(position, dict) else {}
        scale = position.get('Scale') if isinstance(position.get('Scale'), dict) else {}
        point = position.get('Position') if isinstance(position.get('Position'), dict) else {}
        if isinstance(scale.get('x'), (int, float)) and reference_scale:
            ratio = max(scale['x'], 1e-6) / reference_scale
            low, high = SCALE_LIMITS
            ported['scale'] = round(min(high, max(low, ratio ** 0.5)), 4)
        if isinstance(point.get('x'), (int, float)) and isinstance(point.get('y'), (int, float)):
            ported['offset'] = [round(point['x'] / VTS_CANVAS_HEIGHT, 4), round(-point['y'] / VTS_CANVAS_HEIGHT, 4)]

        item = config.get('ItemSettings') if isinstance(config.get('ItemSettings'), dict) else {}
        defaults = {f'ParamAngle{axis}': item.get(f'Multiplier_HeadAngle{axis}') for axis in 'XYZ'}
        rows = config.get('ParameterSettings') if isinstance(config.get('ParameterSettings'), list) else []
        for row in rows:
            if not isinstance(row, dict):
                continue
            hand = HAND_INPUTS.get(row.get('Input'))
            identifier = INPUT_PARAMETERS.get(row.get('Input'))
            if not identifier and not hand:
                continue
            inputs = (row.get('InputRangeLower'), row.get('InputRangeUpper'))
            outputs = (row.get('OutputRangeLower'), row.get('OutputRangeUpper'))
            if not all(isinstance(value, (int, float)) for value in inputs + outputs) or inputs[1] == inputs[0]:
                continue
            gain = (outputs[1] - outputs[0]) / (inputs[1] - inputs[0])
            multiplier = defaults.get(identifier)
            if isinstance(multiplier, (int, float)):
                gain *= multiplier
            smoothing = row.get('Smoothing')
            output = row.get('OutputLive2D')
            target = output.strip() if isinstance(output, str) and output.strip() else identifier
            ported['params'][target] = {
                'gain': round(gain, 4),
                'smoothing': smoothing if isinstance(smoothing, (int, float)) else 0,
            }
            ported['mappings'].append({
                'input': str(row.get('Input') or ''),
                'output': target,
                'smoothing': smoothing if isinstance(smoothing, (int, float)) else 0,
            })
            if hand and target:
                ported['hands'].setdefault(hand[0], {})[hand[1]] = target
            axis = HEAD_AXES.get(identifier)
            if axis and target:
                head_candidates.setdefault(axis, []).append(target)
    # A model can map the same face input to several outputs (DeepSeek: AngleX for the head and
    # PositionX for the body). Only a target that is actually a head angle may replace ParamAngle*;
    # a body/position target keeps the standard parameter, which is what those rigs expect.
    for axis, candidates in head_candidates.items():
        standard = f'ParamAngle{axis}'
        body_standard = f'ParamBodyAngle{axis}'
        head = ''
        for candidate in candidates:
            if candidate == standard:
                break
            if re.search(r'angle', candidate, re.I) and not re.search(r'body|hip|position', candidate, re.I):
                head = candidate
                break
        if head:
            ported['head'][axis] = head
        # VTube Studio maps the same face input to a torso target too: ParamBodyAngle* on a
        # standard rig, Position* on a physics rig (DeepSeek: PositionZ -> ParamBodyAngleZ).
        # Whichever the row names, that is the parameter the torso actually listens on.
        body = ''
        for candidate in candidates:
            if candidate in (head, standard) or candidate == body_standard:
                continue
            if re.search(r'body|position', candidate, re.I):
                body = candidate
                break
        if body:
            ported['body'][axis] = body
    return ported
