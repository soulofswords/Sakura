"""Game-first local-model selection. No inference or model downloads in the probe."""
import math
import sys

SMALL_MODEL='qwen3-vl:2b-instruct'


def snapshot():
    from game_detection import game_session
    try:game=game_session()
    except Exception:return {'detected':False,'name':'','gpus':[],'detection_error':True}
    if game.get('detected') and sys.platform=='win32':
        try:
            from hardware_metrics import sample_windows
            game={**game,'gpus':sample_windows().get('gpus',[])}
        except Exception:game={**game,'gpus':[]}
    return game


def decision(cfg,game):
    active=game.get('detected') is True
    model=(cfg.get('game_ollama_model') or SMALL_MODEL) if active else cfg['ollama_model']
    result={'active':active,'model':model,'blocked':False,'reason':''}
    if game.get('detection_error'):
        return {**result,'blocked':True,'reason':'Game detection is unavailable. Local AI is paused; retry after checking the running game.'}
    if not active:return result
    rows=[g for g in game.get('gpus',[]) if isinstance(g,dict) and all(type(g.get(k)) in (int,float) and math.isfinite(g[k]) for k in ('vram_total_bytes','vram_used_bytes','vram_percent'))
          and g['vram_total_bytes']>0 and 0<=g['vram_used_bytes']<=g['vram_total_bytes'] and 0<=g['vram_percent']<=100]
    if not rows:
        return {**result,'blocked':True,'reason':'A game is running, but available VRAM could not be measured. Local AI is paused to avoid loading over the game.'}
    # Conservative headroom estimate, including context/vision overhead. This is
    # not a promise that a model fits: allocation can change after the sample.
    import re
    size=re.search(r'(\d+(?:\.\d+)?)b(?:\b|[-:])',model,re.I)
    parameters=float(size.group(1)) if size else 4
    required=max(3,parameters*.6+1.8)*1024**3
    required+=max(0,int(cfg.get('ollama_context',4096))-4096)*65536
    dedicated=[g for g in rows if g['vram_total_bytes']>=4*1024**3] or rows
    free=min(g['vram_total_bytes']-g['vram_used_bytes'] for g in dedicated)
    if any(g['vram_percent']>=90 for g in dedicated) or free<required:
        return {**result,'blocked':True,'vram_pressure':True,'reason':f'A game is running with only {free/1024**3:.1f} GB VRAM free; local AI needs an estimated {required/1024**3:.1f} GB headroom. Local AI is paused.'}
    return result
