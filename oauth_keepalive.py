"""Keep an approved Google grant alive without asking the user to sign in again.

Google revokes a refresh token after six months without use, and every access token lasts
about an hour. Touching each saved grant on a timer keeps the grant alive, so a companion
left closed for a season still opens the Calendar and Drive tools on the first try.

Nothing here connects an account, widens a scope, or reads any data: it only refreshes a
grant the user already approved. LinkedIn is not handled because its flow hands out no
refresh token at all, so there is nothing to refresh.
"""
import threading

INTERVAL = 12 * 60 * 60
FIRST_DELAY = 90

_stop = threading.Event()
_thread = None
_lock = threading.RLock()


def refresh_once():
    """Refresh every saved Google grant. Returns True when the sign-in is still good."""
    from agent_calendar import google_calendar
    try:
        # _auth refreshes when the access token is within 30 seconds of expiry, which it
        # always is after an hour, so this is the same code path the tools already use.
        google_calendar._auth()
        return True
    except Exception:
        return False


def _loop():
    if _stop.wait(FIRST_DELAY):
        return
    while not _stop.is_set():
        try:
            refresh_once()
        except Exception:
            # A failed refresh must never take down the thread; the tools report the
            # problem with a reconnect hint the next time the user actually asks.
            pass
        if _stop.wait(INTERVAL):
            return


def start():
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return False
        _stop.clear()
        _thread = threading.Thread(target=_loop, name='sakura-oauth-keepalive', daemon=True)
        _thread.start()
        return True


def stop():
    """Stop the timer; the saved grant itself is left untouched."""
    _stop.set()
