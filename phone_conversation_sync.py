"""Paired-phone dialogue exchange; copies dialogue, never facts or permissions."""
import hashlib
import json
import sqlite3
from pathlib import Path
from agent_history import redact_text


def exchange(model, device, messages, database, pc_id):
    if not isinstance(device,str) or len(device)!=64 or any(c not in '0123456789abcdef' for c in device):
        raise ValueError('A verified paired device is required.')
    if not isinstance(messages,list) or len(messages)>200 or len(json.dumps(messages).encode())>180_000:
        raise ValueError('Share at most 200 messages within 180 KB.')
    clean=[]
    for row in messages:
        if not isinstance(row,dict) or set(row)!={'role','content'} or row['role'] not in ('user','assistant') or not isinstance(row['content'],str) or len(row['content'])>16000:
            raise ValueError('Only user and assistant dialogue may be shared.')
        clean.append({'role':row['role'],'content':redact_text(row['content'])})
    payload=json.dumps(clean,ensure_ascii=False)
    digest=hashlib.sha256(payload.encode()).hexdigest()
    row_digests=[hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest() for row in clean]
    path=Path(database);path.parent.mkdir(parents=True,exist_ok=True)
    with model._lock, sqlite3.connect(path,timeout=10) as db:
        db.execute('PRAGMA secure_delete=ON')
        db.execute('CREATE TABLE IF NOT EXISTS phones (device TEXT PRIMARY KEY, messages TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS receipts (device TEXT, digest TEXT, PRIMARY KEY(device,digest))')
        db.execute('BEGIN IMMEDIATE')
        previous=db.execute('SELECT messages FROM phones WHERE device=?',(device,)).fetchone()
        old=json.loads(previous[0]) if previous else []
        seen=db.execute('SELECT 1 FROM receipts WHERE device=? AND digest=?',(device,digest)).fetchone()
        added=0
        if not seen:
            overlap=0
            for n in range(1,min(len(old),len(clean))+1):
                if old[-n:]==row_digests[:n]:overlap=n
            incoming=clean[overlap:]
            # These are raw turns; the fact ledger's separate admission rules still apply.
            if incoming and model.history[-len(incoming):]!=incoming:
                previous_history=list(model.history)
                try:
                    model.history=[*model.history,*incoming][-200:]
                    model._save_memory()
                    added=len(incoming)
                except Exception:
                    model.history=previous_history
                    raise
            # Only digests are needed to identify the already-transferred prefix.
            db.execute('INSERT OR REPLACE INTO phones VALUES (?,?)',(device,json.dumps(row_digests)))
            db.execute('INSERT INTO receipts VALUES (?,?)',(device,digest))
            db.execute('DELETE FROM receipts WHERE rowid NOT IN (SELECT rowid FROM receipts ORDER BY rowid DESC LIMIT 1000)')
            db.execute('DELETE FROM phones WHERE rowid NOT IN (SELECT rowid FROM phones ORDER BY rowid DESC LIMIT 32)')
        from conversation_transfer import snapshot
        packet=snapshot(model,pc_id)
    return {**packet,'imported':added,'automatic_sync':True}
