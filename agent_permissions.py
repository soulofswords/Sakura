import copy
import json
import threading
import uuid
from pathlib import Path


def directory_identity(value):
    original=Path(value).expanduser();resolved=original.resolve(strict=True)
    if not resolved.is_dir() or str(original.absolute()).casefold()!=str(resolved).casefold():
        raise ValueError('Workspace or command folder changed. Review a fresh action.')
    info=resolved.stat()
    return {'path':str(resolved),'device':info.st_dev,'inode':info.st_ino}


class CommandPermissions:
    def __init__(self, path=None):
        self.lock=threading.RLock()
        self.items={}
        self.path=Path(path) if path else None
        if self.path:
            self._load()

    @staticmethod
    def signature(action):
        from agent_runtime import digest
        return digest({key:action[key] for key in ('tool','arguments','schema_hash','bindings')})

    def _load(self):
        """Read persisted command permissions from disk. Corrupt or oversized files are skipped."""
        if not self.path or not self.path.exists():
            return
        try:
            if self.path.stat().st_size > 2_000_000:
                return
            data=json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(data, dict) or data.get('version') != 1:
                return
            items=data.get('items', {})
            if not isinstance(items, dict) or len(items) > 50:
                return
            import time
            now = time.time()
            for identifier, item in items.items():
                if not isinstance(identifier, str) or not isinstance(item, dict):
                    continue
                if not item.get('signature') or not item.get('command'):
                    continue
                # Expire entries older than 30 days (TTL)
                created = item.get('created_at')
                if created and now - created > 30 * 86400:
                    continue
                self.items[identifier]=item
        except (OSError, ValueError, TypeError):
            pass

    def _save(self):
        if not self.path:
            return
        try:
            import time
            now = time.time()
            # Clean up expired entries on save
            self.items = {k: v for k, v in self.items.items() if not v.get('created_at') or now - v['created_at'] <= 30 * 86400}
            from atomic_state import atomic_text, state_lock
            with state_lock(self.path):
                atomic_text(self.path, json.dumps({'version':1,'items':self.items}, ensure_ascii=False))
        except OSError:
            pass

    def grant(self,action):
        if action['tool']!='shell.run':raise ValueError('Only exact shell commands can be allow-listed.')
        signature=self.signature(action)
        with self.lock:
            if any(item['signature']==signature for item in self.items.values()):return
            if len(self.items)>=50:raise ValueError('Revoke an existing command permission first (limit 50).')
            identifier=uuid.uuid4().hex
            import time
            self.items[identifier]={'id':identifier,'signature':signature,'command':action['arguments']['command'],
                                    'cwd':action['arguments']['cwd'],'workspace':action['bindings']['workspace']['path'],
                                    'backend':action['arguments'].get('backend','local'),
                                    'created_at':time.time()}
            self._save()

    def allows(self,action):
        if action['tool']!='shell.run':return False
        signature=self.signature(action)
        import time
        now = time.time()
        with self.lock:
            for item in self.items.values():
                if item['signature']==signature:
                    # Check TTL
                    created = item.get('created_at')
                    if created and now - created > 30 * 86400:
                        return False
                    return True
            return False

    def list(self):
        with self.lock:return [copy.deepcopy({k:v for k,v in item.items() if k!='signature'}) for item in self.items.values()]

    def revoke(self,identifier):
        with self.lock:
            self.items.pop(identifier, None)
            self._save()
        return {'ok':True}

    def clear(self):
        with self.lock:
            self.items.clear()
            self._save()
