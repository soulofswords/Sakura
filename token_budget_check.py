"""Daily token budget for Teacher-mode replies.

The budget is deliberately local and simple: a JSON file beside the other
desktop profile files.  It counts an approximate number of tokens per Teacher
turn, resets when the calendar day changes, and is shared by every inference
surface that uses the normal chat path.
"""
import json
import threading
from contextlib import nullcontext as _null_lock
from datetime import date
from pathlib import Path

try:  # Use the same atomic writer as the rest of the desktop state.
    from atomic_state import atomic_text, state_lock
except ImportError:  # pragma: no cover - standalone use/tests
    atomic_text = None
    state_lock = None

DEFAULT_BUDGET_PATH = Path(__file__).resolve().parent / 'desktop-profile' / 'token_budget.json'
DEFAULT_LIMIT = 100000
EXHAUSTED_MESSAGE = ('Token budget exhausted for today. Switch to Friend mode for casual chat, '
                     'or add more tokens in Settings.')
_lock = threading.RLock()


def _path(budget_path=None):
    return Path(budget_path) if budget_path is not None else DEFAULT_BUDGET_PATH


def _today():
    return date.today().isoformat()


def _valid_limit(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _read(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, budget):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(budget, ensure_ascii=False, indent=2)
    if atomic_text is not None:
        atomic_text(path, payload)
    else:
        path.write_text(payload, encoding='utf-8')


def load_budget(budget_path=None):
    """Load the daily budget; invalid values fall back and a new day resets usage."""
    path = _path(budget_path)
    data = _read(path)
    limit = data.get('daily_limit', DEFAULT_LIMIT)
    used = data.get('used_today', 0)
    if not _valid_limit(limit):
        limit = DEFAULT_LIMIT
    if not isinstance(used, int) or isinstance(used, bool) or used < 0:
        used = 0
    today = _today()
    if data.get('date') != today:
        used = 0
    return {'daily_limit': limit, 'used_today': used, 'date': today}


def status(budget_path=None):
    """Return the read-only shape used by the HTTP status endpoint."""
    budget = load_budget(budget_path)
    used, limit = budget['used_today'], budget['daily_limit']
    remaining = max(0, limit - used)
    return {
        'daily_limit': limit,
        'used_today': used,
        'date': budget['date'],
        'remaining': remaining,
        'exhausted': used >= limit,
        # Older clients used the shorter names.
        'limit': limit,
        'used': used,
    }


def check_budget(budget_path=None, tokens_used=0):
    """Add tokens_used to the running daily total, persist it, and report exhaustion."""
    path = _path(budget_path)
    try:
        increment = int(tokens_used)
    except (TypeError, ValueError):
        increment = 0
    increment = max(0, increment)
    with _lock, (state_lock(path) if state_lock else _null_lock()):
        budget = load_budget(path)
        budget['used_today'] += increment
        budget['date'] = _today()
        try:
            _write(path, budget)
        except OSError:
            pass
    used = budget['used_today']
    limit = budget['daily_limit']
    exhausted = used >= limit
    remaining = max(0, limit - used)
    return {
        'exhausted': exhausted,
        'used': used,
        'limit': limit,
        'used_today': used,
        'daily_limit': limit,
        'remaining': remaining,
        'date': budget['date'],
        'message': EXHAUSTED_MESSAGE if exhausted else f'Token budget: {used}/{limit} used, {remaining} remaining today',
    }


def charge_tokens(tokens_used=0, budget_path=None):
    """Record tokens after a reply.  A no-op for zero/negative estimates."""
    return check_budget(budget_path=budget_path, tokens_used=tokens_used)


def set_limit(limit, budget_path=None):
    """Set the daily limit without changing today's usage."""
    if not _valid_limit(limit):
        raise ValueError('The daily token limit must be a positive whole number.')
    path = _path(budget_path)
    with _lock, (state_lock(path) if state_lock else _null_lock()):
        budget = load_budget(path)
        budget['daily_limit'] = limit
        budget['date'] = _today()
        _write(path, budget)
    return status(path)


def reset_budget(budget_path=None):
    """Zero the used counter for a new day, keeping the configured daily limit."""
    path = _path(budget_path)
    with _lock, (state_lock(path) if state_lock else _null_lock()):
        budget = load_budget(path)
        budget['used_today'] = 0
        budget['date'] = _today()
        try:
            _write(path, budget)
            return True
        except OSError:
            return False
