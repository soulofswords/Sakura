"""Bounded, plugin-owned custom input parameter definitions."""
import math
import re
import threading

from agent_connections import secret_get, secret_set

_lock = threading.RLock()
SLOT = 'vts-custom-parameters'


def definitions():
    saved = secret_get(SLOT)
    return saved if isinstance(saved, dict) else {}


def change(owner, data, delete=False):
    name = data.get('parameterName')
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9]{4,32}', name):
        raise ValueError('Parameter names must contain 4–32 letters and digits.')
    with _lock:
        saved = definitions()
        previous = saved.get(name)
        if previous and previous.get('owner') != owner:
            raise ValueError('This parameter belongs to another plugin.')
        if delete:
            if not previous:
                raise ValueError('Unknown custom parameter.')
            del saved[name]
        else:
            values = [data.get('min'), data.get('max'), data.get('defaultValue')]
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                   or abs(v) > 1_000_000 for v in values):
                raise ValueError('Parameter bounds and default must be finite numbers within ±1000000.')
            low, high, default = values
            if low >= high or not low <= default <= high:
                raise ValueError('The default must fall within increasing parameter bounds.')
            if not previous and (len(saved) >= 300 or sum(p.get('owner') == owner for p in saved.values()) >= 100):
                raise ValueError('Custom parameter limit reached.')
            explanation = data.get('explanation', '')
            if not isinstance(explanation, str) or len(explanation) > 255:
                raise ValueError('Parameter explanation must be at most 255 characters.')
            saved[name] = {'name': name, 'owner': owner, 'minimum': low, 'maximum': high,
                           'defaultValue': default, 'explanation': explanation}
        secret_set(SLOT, saved)
        return {'parameterName': name}


def public():
    return [{key: value for key, value in row.items() if key != 'owner'} for row in definitions().values()]
