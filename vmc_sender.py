"""Send VMC protocol OSC messages to another app (VSeeFace, VTube Studio, Warudo, ...).

The browser sends tracking samples over the local WebSocket; this module encodes them as
OSC and sends them over UDP. No third-party dependency: the OSC encoder is small and local.
"""
from __future__ import annotations

import math
import socket
import struct
import threading
import time


HUMANOID_BONES = {'Hips', 'Spine', 'Chest', 'UpperChest', 'Neck', 'Head', 'Jaw', 'LeftEye', 'RightEye'}
for _side in ('Left', 'Right'):
    HUMANOID_BONES.update(_side + part for part in ('Shoulder', 'UpperArm', 'LowerArm', 'Hand', 'UpperLeg', 'LowerLeg', 'Foot', 'Toes'))
    HUMANOID_BONES.update(_side + finger + joint for finger in ('Thumb', 'Index', 'Middle', 'Ring', 'Little')
                          for joint in ('Proximal', 'Intermediate', 'Distal'))


def _number(value, limit=10000):
    value = float(value)
    if not math.isfinite(value) or abs(value) > limit:
        raise ValueError('VMC numbers must be finite and within bounds')
    return value


def _name(value):
    if not isinstance(value, str) or not value or '\0' in value or len(value.encode('utf8')) > 128:
        raise ValueError('Invalid VMC name')
    return value


def _transform(value):
    if not isinstance(value, dict):
        raise ValueError('Invalid VMC transform')
    position, quaternion = value.get('position'), value.get('quaternion')
    if not isinstance(position, (list, tuple)) or len(position) != 3 or not isinstance(quaternion, (list, tuple)) or len(quaternion) != 4:
        raise ValueError('VMC transform requires position[3] and quaternion[4]')
    position = [_number(component) for component in position]
    quaternion = [_number(component) for component in quaternion]
    norm = math.sqrt(sum(component * component for component in quaternion))
    if norm < 1e-8:
        raise ValueError('Invalid VMC quaternion')
    return position + [component / norm for component in quaternion]


def _bundles(messages):
    # Stay below common Ethernet MTUs instead of fragmenting full-body UDP frames.
    header = b'#bundle\0' + struct.pack('>Q', 1)
    bundle = header
    for message in messages:
        item = struct.pack('>i', len(message)) + message
        if len(bundle) + len(item) > 1400:
            yield bundle
            bundle = header
        bundle += item
    if len(bundle) > len(header):
        yield bundle


def _sample_messages(sample):
    if not isinstance(sample, dict):
        raise ValueError('VMC sample must be an object')
    messages = []
    if 'root' in sample:
        messages.append(_osc_message('/VMC/Ext/Root/Pos', 'sfffffff', ['root'] + _transform(sample['root'])))
    bones = sample.get('bones', {})
    trackers = sample.get('trackers', {})
    blends = sample.get('blendshapes', {})
    if not isinstance(bones, dict) or len(bones) > 55 or not isinstance(trackers, dict) or len(trackers) > 16 or not isinstance(blends, dict) or len(blends) > 256:
        raise ValueError('Invalid VMC sample collections')
    for name, transform in bones.items():
        if name not in HUMANOID_BONES:
            raise ValueError('Unknown humanoid bone')
        messages.append(_osc_message('/VMC/Ext/Bone/Pos', 'sfffffff', [name] + _transform(transform)))
    for name, transform in trackers.items():
        messages.append(_osc_message('/VMC/Ext/Tra/Pos', 'sfffffff', [_name(name)] + _transform(transform)))
    if 'head' in sample:
        head = sample['head']
        if not isinstance(head, dict):
            raise ValueError('Invalid legacy VMC head')
        position = [_number(head.get(axis, 0)) for axis in ('x', 'y', 'z')]
        rotation = [_number(head.get(axis, 0), 36000) for axis in ('rx', 'ry', 'rz')]
        messages.append(_osc_message('/VMC/Ext/Tra/Pos', 'sfffffff', ['Head'] + position + list(_euler_xyz_quat(*rotation))))
    for name, value in blends.items():
        messages.append(_osc_message('/VMC/Ext/Blend/Val', 'sf', [_name(name), max(0, min(1, _number(value)))]))
    messages.append(_osc_message('/VMC/Ext/Blend/Apply', '', []))
    messages.append(_osc_message('/VMC/Ext/OK', 'i', [1]))
    messages.append(_osc_message('/VMC/Ext/T', 'f', [time.monotonic() % 86400]))
    return messages


def _pad(data: bytes) -> bytes:
    return data + b"\0" * ((4 - len(data) % 4) % 4)


def _osc_string(value: str) -> bytes:
    return _pad(value.encode("utf-8") + b"\0")


def _osc_message(address: str, tags: str, values) -> bytes:
    out = _osc_string(address) + _osc_string("," + tags)
    for tag, value in zip(tags, values):
        if tag == "f":
            out += struct.pack(">f", float(value))
        elif tag == "i":
            out += struct.pack(">i", int(value))
        elif tag == "s":
            out += _osc_string(str(value))
    return out


def _euler_xyz_quat(rx, ry, rz):
    # The page sends THREE.Euler XYZ angles in degrees; a VMC tracker carries a quaternion.
    x, y, z = math.radians(float(rx)), math.radians(float(ry)), math.radians(float(rz))
    c1, c2, c3 = math.cos(x / 2), math.cos(y / 2), math.cos(z / 2)
    s1, s2, s3 = math.sin(x / 2), math.sin(y / 2), math.sin(z / 2)
    return (
        s1 * c2 * c3 + c1 * s2 * s3,
        c1 * s2 * c3 - s1 * c2 * s3,
        c1 * c2 * s3 + s1 * s2 * c3,
        c1 * c2 * c3 - s1 * s2 * s3,
    )


class VMCSender:
    def __init__(self):
        self._lock = threading.Lock()
        self._socket = None
        self._target = None
        self._enabled = False
        self._sent = 0
        self._error = ""
        self._blend_names = set()

    def configure(self, host="127.0.0.1", port=39539, enabled=True):
        host = str(host or "127.0.0.1").strip()[:64]
        try:
            port = int(port)
        except (TypeError, ValueError):
            port = 39540
        if not 1 <= port <= 65535:
            port = 39540
        with self._lock:
            self._target = (host, port)
            self._enabled = bool(enabled)
            if self._socket is None:
                self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self._socket.setblocking(False)
            self._error = ''
        return self.status()

    def stop(self):
        with self._lock:
            self._enabled = False
            if self._socket is not None:
                try:
                    self._socket.close()
                except OSError:
                    pass
                self._socket = None
        return self.status()

    def status(self):
        with self._lock:
            return {
                "enabled": self._enabled,
                "host": self._target[0] if self._target else "",
                "port": self._target[1] if self._target else 0,
                "sent": self._sent,
                "error": self._error,
            }

    def send(self, sample):
        try:
            messages = _sample_messages(sample)
            with self._lock:
                if not self._enabled or self._socket is None or not self._target:
                    return False
                names = set(sample.get('blendshapes', {}))
                resets = [_osc_message('/VMC/Ext/Blend/Val', 'sf', [name, 0]) for name in sorted(self._blend_names - names)]
                for packet in _bundles(resets + messages):
                    self._socket.sendto(packet, self._target)
                self._blend_names = names
                self._sent += 1
                self._error = ""
            return True
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            with self._lock:
                self._error = str(exc)[:200]
            return False


sender = VMCSender()
