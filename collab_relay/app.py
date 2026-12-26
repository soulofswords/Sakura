"""Optional single-worker signaling relay. Never relays media or model data."""
import asyncio
import json
import re

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

app = FastAPI()
rooms = {}
room_locks = {}


@app.get('/health')
async def health():
    return {'service': 'sakura-collab-relay'}


async def receive(socket, timeout):
    raw = await asyncio.wait_for(socket.receive_text(), timeout)
    if len(raw) > 65536:
        raise ValueError('Signal too large')
    item = json.loads(raw)
    if not isinstance(item, dict):
        raise ValueError('Expected a signal')
    return item


async def send(socket, data):
    await asyncio.wait_for(socket.send_json(data), 5)


@app.websocket('/ws/{room}')
async def relay(socket: WebSocket, room: str):
    await socket.accept()
    if not re.fullmatch(r'[A-Za-z0-9_-]{8,32}', room):
        return await socket.close(1008)
    joined = False
    try:
        hello = await receive(socket, 10)
        peer = hello.get('peer')
        if hello.get('type') != 'join' or not isinstance(peer, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', peer):
            return await socket.close(1008)
        if room not in rooms and len(rooms) >= 512:
            return await socket.close(1013)
        members = rooms.setdefault(room, {})
        if len(members) >= 6 or peer in members:
            await send(socket, {'type':'room_full' if peer not in members else 'duplicate_peer'})
            return await socket.close()
        others = dict(members)
        members[peer] = socket
        joined = True
        await send(socket, {'type':'joined', 'initiator':not others, 'peers':list(others)})
        for remote in others.values():
            await send(remote, {'type':'peer_joined', 'peer':peer})
        while True:
            msg = await receive(socket, 3600)
            target = msg.get('to')
            if not isinstance(target, str) or target == peer or target not in members:
                continue
            if msg.get('type') in ('offer', 'answer', 'ice') and isinstance(msg.get('data'), dict):
                await send(members[target], {'type':msg['type'], 'from':peer, 'data':msg['data']})
    except (WebSocketDisconnect, OSError, RuntimeError, ValueError, KeyError, RecursionError, asyncio.TimeoutError):
        pass
    finally:
        if joined:
            members.pop(peer, None)
            if not members:
                rooms.pop(room, None)
            else:
                await asyncio.gather(*(send(s, {'type':'peer_left','from':peer}) for s in list(members.values())), return_exceptions=True)
